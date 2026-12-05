import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlencode
from unittest.mock import AsyncMock, patch

from fastapi import FastAPI

from server.test_auth import asgi_request
from server.workroom import Workroom, workroom_router
from server.workroom_agents import _codex, _codex_thread_params, _pi_error


class WorkroomTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.project = self.root / "projects" / "example"
        self.project.mkdir(parents=True)
        self.state = self.root / "state"
        self.options = patch("server.workroom.agent_options", new_callable=AsyncMock, return_value=(
            {"codex": True, "pi": False},
            [{"id": "test", "label": "Test model", "agent": "codex", "api_key": "private-test-value"}],
        ))
        self.options.start()
        self.addCleanup(self.options.stop)

    async def test_configured_baseline_is_default_and_old_projects_stay_accessible(self):
        baseline = self.project.parent / "new-baseline"
        baseline.mkdir()
        workroom = Workroom(self.state, self.project.parent, None, single_project=baseline)

        config = await workroom.bootstrap()

        self.assertEqual(config["default_project"], baseline.name)
        self.assertEqual(workroom.projects()[self.project.name], self.project)

    def client(self):
        app = FastAPI()
        app.include_router(workroom_router(Workroom(self.state, self.project.parent, None)))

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
            "project": "example", "agent": "codex", "model": "test", "reasoning": "low",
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
            "hello", "first [redacted]", "stopped",
        ])
        self.assertEqual(detail["cursor"], 3)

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
        workroom = Workroom(self.state, self.project.parent, None)
        self.assertEqual(workroom._events(session.rsplit("/", 1)[-1], 0), [])
        config = (await client("GET", "/relay/workroom/bootstrap")).json()
        self.assertEqual([item["id"] for item in config["sessions"]], [other.rsplit("/", 1)[-1]])

    async def test_pi_failure_is_actionable_and_does_not_echo_provider_details(self):
        self.assertEqual(str(_pi_error("HTTP 403 Provider rejected the request")),
                         "模型服务返回 HTTP 403：服务商拒绝访问，请检查账号权限、来源限制或套餐状态")
        self.assertEqual(str(_pi_error("Error reading response: malformed server-sent event JSON.")),
                         "Pi 收到的 SSE 流格式异常；请检查服务商的流式接口兼容性")
        failure = _pi_error("HTTP 401 https://private.example/v1?token=must-not-leak")
        self.assertNotIn("private.example", str(failure))
        self.assertNotIn("must-not-leak", str(failure))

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

    async def test_only_configured_project_children_can_start_sessions(self):
        (self.project.parent / "link").symlink_to(self.root, target_is_directory=True)
        (self.project.parent / ".hidden").mkdir()
        client = self.client()
        response = await client("GET", "/relay/workroom/bootstrap")
        self.assertEqual(response.json()["projects"], [{"id": "example", "name": "example"}])
        escaped = await client("POST", "/relay/workroom/sessions", {
            "project": "link", "agent": "codex", "model": "test",
        })
        self.assertEqual(escaped.status_code, 404)


class WorkroomAgentToolTest(unittest.IsolatedAsyncioTestCase):
    async def test_codex_start_and_resume_use_supported_scoped_sandbox_protocol(self):
        from contextlib import asynccontextmanager

        for saved in (False, True):
            with self.subTest(saved=saved), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                project = root / "project"
                project.mkdir()
                state = root / "state"
                state.mkdir()
                if saved:
                    (state / "codex-thread.json").write_text(json.dumps("stored-thread"))
                sent = []
                incoming = asyncio.Queue()

                @asynccontextmanager
                async def process(*args, **kwargs):
                    yield object()

                async def send(_process, value):
                    sent.append(value)
                    if value.get("id") in {1, 2}:
                        result = {"thread": {"id": "stored-thread"}} if value["id"] == 2 else {}
                        await incoming.put({"id": value["id"], "result": result})
                    elif value.get("id") == 3:
                        await incoming.put({"method": "turn/completed", "params": {"turn": {"status": "completed"}}})

                async def receive(_process, _stop):
                    return await incoming.get()

                async def emit(*args):
                    return None

                with patch("server.workroom_agents._agent_process", process), \
                     patch("server.workroom_agents._send", send), \
                     patch("server.workroom_agents._next", receive):
                    await _codex({"id": "f" * 32, "reasoning": "low"}, project, "task", True,
                                 "gpt-test", emit, asyncio.Event(), state, None,
                                 [{"path": str(state / "screen.png"), "mime": "image/png"}])
                turn = next(item for item in sent if item.get("method") == "turn/start")
                self.assertEqual(turn["params"]["input"][1], {"type": "localImage", "path": str(state / "screen.png")})

                method = "thread/resume" if saved else "thread/start"
                request = next(item for item in sent if item.get("method") == method)
                self.assertEqual(request["params"]["sandbox"], "workspace-write")
                self.assertEqual(request["params"]["runtimeWorkspaceRoots"], [str(project.resolve())])
                self.assertEqual("dynamicTools" in request["params"], not saved)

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

    def test_file_tools_reject_escaping_and_private_targets(self):
        from server.workroom_tools import file_tool

        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            for path in ("../outside.txt", "/tmp/outside.txt", ".env", "backend/settings.json"):
                with self.subTest(path=path):
                    self.assertFalse(file_tool(project, {"operation": "write", "path": path, "text": "fixture"})[0])
            (project / "linked").symlink_to("/tmp")
            self.assertFalse(file_tool(project, {"operation": "write", "path": "linked/outside.txt", "text": "fixture"})[0])
            self.assertTrue(file_tool(project, {"operation": "write", "path": "fixture.txt", "text": "fixture"})[0])
            self.assertEqual(file_tool(project, {"operation": "read", "path": "fixture.txt"}), (True, "fixture"))


class PiStreamCompatibilityTest(unittest.TestCase):
    def test_splits_independent_packets_but_preserves_multiline_json(self):
        from server.workroom_pi_transport import _normalize_event

        adjacent_packets = [b'data: {"choices":[]}\r\n', b'data: {"choices":[{}]}\r\n', b'\r\n']
        multiline_json = [b'data: {\n', b'data: "choices":[]\n', b'data: }\n', b'\n']
        self.assertEqual(
            _normalize_event(adjacent_packets),
            b'data: {"choices":[]}\n\ndata: {"choices":[{}]}\n\n',
        )
        self.assertEqual(_normalize_event(multiline_json), b"".join(multiline_json))
