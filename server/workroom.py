"""Mobile-only developer sessions and project previews."""

import asyncio
import base64
import binascii
import shutil
from contextlib import closing, contextmanager
from dataclasses import dataclass
from itertools import islice
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
from threading import Lock
import uuid
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, SecretStr

from server.attachments import AttachmentStore
from server.integrations import ProviderError
from server.workroom_agents import (
    agent_options, responses_available, responses_ca_file, responses_config, run_agent, write_private_json,
)
from server.workroom_tools import command_purpose, session_command


PREVIEW_BYTES = 128 * 1024
IMAGE_LIMIT = 8 * 1024 * 1024
IMAGE_TOTAL_LIMIT = 16 * 1024 * 1024
IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}
REASONING = Literal["", "default", "off", "none", "minimal", "low", "medium", "high", "xhigh", "max"]
PRIVATE_NAMES = {
    "uploads", "provider-settings.json", "tts-settings.json",
    "node_modules", "credentials", "credentials.json", "secrets", "id_rsa", "id_ed25519",
}
PRIVATE_FILE = re.compile(
    r"(^|[_.-])(api[_-]?keys?|credentials?|passwd|private[_-]?key|secrets?|tokens?)([_.-]|$)"
    r"|\.(db|sqlite3?|pem|key|p12|pfx)([-.].*)?$",
    re.IGNORECASE,
)
SECRET_TEXT = re.compile(
    r"(?im)(\bBearer\s+)[\w.~-]{8,}"
    r"|((?:api[_-]?(?:key|token)|password|secret|access[_-]?token)\s*[:=]\s*)[^\s,;]{8,}"
)


class ResponsesSettings(BaseModel):
    base_url: str = Field(max_length=2048)
    api_key: SecretStr = Field(default=SecretStr(""), max_length=8192)


class SessionCreate(BaseModel):
    project: str = Field(min_length=1, max_length=100)
    agent: Literal["codex"] = "codex"
    channel: Literal["official", "responses"] = "official"
    model: str = Field(default="", max_length=250)
    reasoning: REASONING = ""


class SessionUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=120)
    model: str | None = Field(default=None, max_length=250)
    reasoning: REASONING | None = None


class Prompt(BaseModel):
    text: str = Field(default="", max_length=16000)
    allow_tools: bool = False
    images: list[str] = Field(default_factory=list, max_length=8)


class Approval(BaseModel):
    allow: bool
    remember: bool = False
    id: str = Field(min_length=1, max_length=64)


class Answer(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    answers: dict[str, str] = Field(max_length=20)


@dataclass
class ActiveRun:
    stop: asyncio.Event
    approval: asyncio.Future | None = None
    approval_id: str | None = None
    command: str | None = None
    questions: list[dict] | None = None
    task: asyncio.Task | None = None


def _private_name(name: str) -> bool:
    return (name.startswith(".") or name.casefold().endswith(".git")
            or name.casefold() in PRIVATE_NAMES or bool(PRIVATE_FILE.search(name)))


def _unavailable() -> HTTPException:
    return HTTPException(404, "Project path unavailable")


def development_project(value, protected=()) -> Path | None:
    if not value:
        return None
    candidate = Path(value)
    path = candidate.resolve()
    if not candidate.is_absolute() or candidate.is_symlink() or path.name != "sienna-home-dev":
        return None
    if not ((path / ".git" / "HEAD").is_file() or (path / ".git").is_file()):
        return None
    for item in protected:
        blocked = Path(item).resolve()
        if path.is_relative_to(blocked) or blocked.is_relative_to(path):
            return None
    return path


class Workroom:
    def __init__(self, state_dir: Path, executor, *,
                 single_project: Path | None = None, private_paths=()):
        self.state_dir = state_dir.resolve()
        self.single_project = single_project
        self.executor = executor
        self.responses_path = self.state_dir / "responses-credentials.json"
        self.private_paths = (self.state_dir, *(Path(path).resolve() for path in private_paths))
        self.active = {}
        self.session_approvals = set()
        self.image_stores = {}
        self.mutation_lock = Lock()
        self.workspace_busy = lambda: False
        self._init_lock = Lock()
        self._initialized = False

    @contextmanager
    def db(self):
        self.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.state_dir / "workroom.sqlite3")) as db, db:
            db.row_factory = sqlite3.Row
            with self._init_lock:
                if not self._initialized:
                    db.executescript("""
                        CREATE TABLE IF NOT EXISTS workroom_session (
                            id TEXT PRIMARY KEY, project TEXT NOT NULL, agent TEXT NOT NULL,
                            model TEXT NOT NULL, reasoning TEXT NOT NULL, title TEXT NOT NULL,
                            status TEXT NOT NULL, cursor INTEGER NOT NULL DEFAULT 0,
                            channel TEXT NOT NULL DEFAULT 'official'
                        );
                        CREATE TABLE IF NOT EXISTS workroom_event (
                            session_id TEXT NOT NULL, id INTEGER NOT NULL, type TEXT NOT NULL,
                            text TEXT NOT NULL, PRIMARY KEY(session_id, id)
                        );
                    """)
                    columns = {row["name"] for row in db.execute("PRAGMA table_info(workroom_session)")}
                    if "channel" not in columns:
                        db.execute("ALTER TABLE workroom_session ADD COLUMN channel TEXT NOT NULL DEFAULT 'official'")
                    interrupted = db.execute(
                        "UPDATE workroom_session SET status = 'stopped' WHERE status IN ('running', 'stopping') RETURNING id"
                    ).fetchall()
                    for row in interrupted:
                        self._append(db, row["id"], "status", "stopped")
                    db.commit()
                    self._initialized = True
            yield db

    def is_private(self, path: Path) -> bool:
        return any(path.is_relative_to(private) for private in self.private_paths)

    def projects(self) -> dict[str, Path]:
        path = development_project(self.single_project, self.private_paths)
        return {path.name: path} if path else {}

    def _project(self, project_id: str) -> Path:
        path = self.projects().get(project_id)
        if path is None:
            raise _unavailable()
        return path

    def project(self, session_id: str) -> Path:
        session = self.session(session_id)
        self._require_codex(session)
        return self._project(session["project"])

    def session(self, session_id: str) -> dict:
        with self.db() as db:
            row = db.execute("SELECT * FROM workroom_session WHERE id = ?", (session_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "Workroom session unavailable")
        return dict(row)

    def _responses_connection(self):
        try:
            saved = json.loads(self.responses_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return responses_config(os.environ.get("WORKROOM_RESPONSES_BASE_URL", ""),
                                    os.environ.get("WORKROOM_RESPONSES_API_KEY", ""))
        except (OSError, ValueError):
            return None
        if isinstance(saved, dict) and all(isinstance(saved.get(field), str) for field in ("base_url", "api_key")):
            return responses_config(saved["base_url"], saved["api_key"])
        return None

    @staticmethod
    def _public_responses(connection):
        return {"base_url": connection[0] if connection else "", "configured": connection is not None}

    async def bootstrap(self) -> dict:
        connection = self._responses_connection()
        channels, models = await agent_options(connection)
        with self.db() as db:
            sessions = [dict(row) for row in db.execute(
                "SELECT * FROM workroom_session ORDER BY rowid DESC LIMIT 200"
            )]
        projects = self.projects()
        default_project = next((name for name, path in projects.items() if path == self.single_project), None)
        return {
            "projects": [{"id": item, "name": item} for item in sorted(projects, key=str.casefold)],
            "default_project": default_project,
            "channels": channels,
            "responses": self._public_responses(connection),
            "models": [{key: model[key] for key in ("id", "label")}
                       for model in models],
            "sessions": sessions,
        }

    async def _fetch_response_models(self, connection) -> list[dict]:
        if connection is None:
            raise HTTPException(503, "请先配置工作间 Responses API")
        try:
            ids = await self.executor.list_models(
                "openai_compatible", *connection, profile_id="", follow_redirects=False, ca_file=responses_ca_file(),
            )
        except ProviderError:
            raise HTTPException(502, "无法获取 Responses API 模型，请检查地址、密钥、TLS 证书或服务状态") from None
        key = connection[1]
        return [{"id": model, "label": model} for model in ids
                if len(model) <= 250 and model.isprintable() and key not in model]

    async def response_models(self) -> list[dict]:
        return await self._fetch_response_models(self._responses_connection())

    async def save_responses(self, request: ResponsesSettings) -> dict:
        previous = self._responses_connection()
        key = request.api_key.get_secret_value().strip()
        connection = responses_config(request.base_url, key or (previous[1] if previous else ""))
        if connection is None:
            raise HTTPException(422, "请填写有效的 Responses API 地址和密钥")
        if not key and connection != previous:
            raise HTTPException(422, "更换 Responses API 地址时请重新填写密钥")
        models = await self._fetch_response_models(connection)
        if not models:
            raise HTTPException(502, "服务商没有返回可选的模型")
        if self._responses_connection() != previous:
            raise HTTPException(409, "连接配置已修改，请刷新后重试")
        if connection != previous:
            self.state_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            write_private_json(self.responses_path, {"base_url": connection[0], "api_key": connection[1]})
        return {"models": models, "responses": self._public_responses(connection),
                "available": responses_available(connection)}

    @staticmethod
    def _select_model(channel, model, channels, models) -> str:
        if not channels.get(channel):
            raise HTTPException(503, "Codex 渠道当前不可用")
        if channel == "responses":
            if model and model.isprintable() and model == model.strip():
                return model
        else:
            for option in models:
                if not model or option["id"] == model:
                    return option["id"]
        raise HTTPException(422, "请选择可用的工作间模型")

    @staticmethod
    def _require_codex(session):
        if session["agent"] != "codex":
            raise HTTPException(409, "此 Pi 会话仅供查阅，请新建 Codex 会话")

    async def create(self, request: SessionCreate) -> dict:
        self._project(request.project)
        channels, models = await agent_options(self._responses_connection())
        model = self._select_model(request.channel, request.model, channels, models)
        session_id = uuid.uuid4().hex
        with self.db() as db:
            db.execute(
                "INSERT INTO workroom_session (id, project, agent, model, reasoning, title, status, channel)"
                " VALUES (?, ?, 'codex', ?, ?, ?, 'idle', ?)",
                (session_id, request.project, model, request.reasoning, request.project, request.channel),
            )
        return self.session(session_id)

    async def update(self, session_id: str, request: SessionUpdate) -> dict:
        session = self.session(session_id)
        self._require_codex(session)
        if request.model is not None:
            channels, models = await agent_options(self._responses_connection())
            model = self._select_model(session["channel"], request.model, channels, models)
        if session_id in self.active:
            raise HTTPException(409, "Workroom session is running")
        session = self.session(session_id)
        model = session["model"] if request.model is None else model
        with self.db() as db:
            db.execute(
                "UPDATE workroom_session SET title = ?, model = ?, reasoning = ? WHERE id = ?",
                ((request.title or "").strip() or session["title"], model,
                 request.reasoning if request.reasoning is not None else session["reasoning"], session_id),
            )
        return self.session(session_id)

    def delete(self, session_id: str) -> dict:
        if session_id in self.active:
            raise HTTPException(409, "Workroom session is running")
        with self.db() as db:
            row = db.execute("SELECT status FROM workroom_session WHERE id = ?", (session_id,)).fetchone()
            if row is None:
                raise HTTPException(404, "Workroom session unavailable")
            if row["status"] in ("running", "stopping"):
                raise HTTPException(409, "Workroom session is running")
            db.execute("DELETE FROM workroom_event WHERE session_id = ?", (session_id,))
            db.execute("DELETE FROM workroom_session WHERE id = ?", (session_id,))
        self.session_approvals.discard(session_id)
        self.image_stores.pop(session_id, None)
        shutil.rmtree(self.state_dir / "images" / session_id, ignore_errors=True)
        return {"ok": True}

    def _append(self, db, session_id: str, kind: str, text: str):
        cursor = db.execute(
            "UPDATE workroom_session SET cursor = cursor + 1 WHERE id = ? RETURNING cursor", (session_id,)
        ).fetchone()["cursor"]
        db.execute("INSERT INTO workroom_event VALUES (?, ?, ?, ?)", (session_id, cursor, kind, text))

    def _events(self, session_id: str, after: int, limit: int = -1) -> list[dict]:
        with self.db() as db:
            return [dict(row) for row in db.execute(
                "SELECT id, type, text FROM workroom_event WHERE session_id = ? AND id > ? ORDER BY id LIMIT ?",
                (session_id, after, limit),
            )]

    def detail(self, session_id: str, after: int = 0) -> dict:
        session = self.session(session_id)
        run = self.active.get(session_id)
        session["pending_approval"] = (
            {"id": run.approval_id, "command": run.command, "purpose": command_purpose(run.command),
             "can_remember": session_command(run.command) is not None}
            if run and run.command and not run.approval.done() and not run.stop.is_set() else None
        )
        session["pending_question"] = (
            {"id": run.approval_id, "questions": run.questions}
            if run and run.questions and not run.approval.done() and not run.stop.is_set() else None
        )
        session["events"] = self._events(session_id, after)
        return session

    def image_store(self, session_id):
        self.session(session_id)
        if session_id not in self.image_stores:
            self.image_stores[session_id] = AttachmentStore(self.state_dir / "images" / session_id, IMAGE_LIMIT)
        return self.image_stores[session_id]

    def resolve_images(self, session_id, names):
        if not names:
            return []
        from PIL import Image, UnidentifiedImageError

        store = self.image_store(session_id)
        images = []
        total = 0
        for name in dict.fromkeys(names):
            path, mime = store.read(name)
            if mime not in IMAGE_TYPES:
                raise HTTPException(422, "仅支持 JPEG、PNG、WebP 图片")
            total += path.stat().st_size
            if total > IMAGE_TOTAL_LIMIT:
                raise HTTPException(413, "一轮图片总大小不能超过 16 MB")
            try:
                with Image.open(path) as image:
                    if Image.MIME.get(image.format) != mime:
                        raise ValueError("Image format mismatch")
                    image.verify()
            except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
                raise HTTPException(422, "图片无法读取，请重新选择") from None
            images.append({"name": name, "path": str(path), "mime": mime})
        return images

    async def prompt(self, session_id: str, request: Prompt) -> dict:
        session = self.session(session_id)
        self._require_codex(session)
        project = self._project(session["project"])
        prompt = request.text.strip()
        if not prompt and not request.images:
            raise HTTPException(422, "Workroom prompt is empty")
        connection = self._responses_connection()
        channels, models = await agent_options(connection)
        images = await asyncio.to_thread(self.resolve_images, session_id, request.images)
        session = self.session(session_id)
        self._select_model(session["channel"], session["model"], channels, models)
        if session["channel"] == "responses" and self._responses_connection() != connection:
            raise HTTPException(409, "Responses API 连接已修改，请重试")
        if not self.mutation_lock.acquire(blocking=False):
            raise HTTPException(409, "开发工作间正在同步或执行 Git 操作")
        try:
            if self.workspace_busy():
                raise HTTPException(409, "开发工作间正在执行版本管理操作")
            with self.db() as db:
                updated = db.execute("""
                    UPDATE workroom_session SET status = 'running'
                    WHERE id = ? AND NOT EXISTS (
                        SELECT 1 FROM workroom_session WHERE project = ? AND status IN ('running', 'stopping')
                    )
                """, (session_id, session["project"]))
                if not updated.rowcount:
                    raise HTTPException(409, "Workroom project is running")
                redact, _ = self._redactor(models, connection)
                self._append(db, session_id, "user", redact(prompt))
                if images:
                    self._append(db, session_id, "user_images", json.dumps([item["name"] for item in images]))
            run = self.active[session_id] = ActiveRun(stop=asyncio.Event())
            run.task = asyncio.create_task(self._run(
                run, session, project, prompt or "请查看图片。", request.allow_tools, models, images, connection,
            ))
            return {"status": "running"}
        finally:
            self.mutation_lock.release()

    @staticmethod
    def _redactor(models, connection):
        fields = {"api_key", "apiKey", "token", "secret", "password"}
        secrets = {
            value for model in models for key, value in model.items()
            if key in fields and isinstance(value, str) and value
        }
        secrets.update(value for key, value in os.environ.items()
                       if value and len(value) >= 8 and key.endswith(("_KEY", "_TOKEN", "_SECRET", "_PASSWORD")))
        if connection:
            secrets.add(connection[1])
        ordered = sorted(secrets, key=len, reverse=True)

        def redact(text):
            for value in ordered:
                text = text.replace(value, "[redacted]")
            return SECRET_TEXT.sub(lambda match: (match[1] or match[2]) + "[redacted]", text)

        def partial_suffix(text):
            size = 0
            for value in ordered:
                for length in range(min(len(value) - 1, len(text)), size, -1):
                    if text.endswith(value[:length]):
                        size = length
                        break
            return size

        return redact, partial_suffix

    async def _run(self, run: ActiveRun, session: dict, project: Path, prompt: str, allow_tools: bool, models, images, connection):
        session_id = session["id"]
        redact, partial_suffix = self._redactor(models, connection)
        buffered = {}

        def store(kind, text):
            if text:
                with self.db() as db:
                    self._append(db, session_id, kind, text)

        async def emit(kind, text):
            if not text:
                return
            text = redact(buffered.pop(kind, "") + str(text))
            length = partial_suffix(text) if kind in {"delta", "log"} else 0
            if length:
                buffered[kind] = text[-length:]
                text = text[:-length]
            store(kind, text)

        async def approve(command=None, *, questions=None):
            if run.stop.is_set() or run.approval:
                return None
            if questions:
                kind = "question"
                # Redact individual strings before serializing the request for history.
                questions = [
                    {**question, "question": redact(question["question"]),
                     "options": [
                         {"label": option["label"], "description": redact(option["description"])}
                         for option in question["options"]
                         if redact(option["label"]) == option["label"]
                     ]}
                    for question in questions
                ]
                payload = json.dumps(questions, ensure_ascii=False)
            else:
                if not allow_tools or not command or len(command) > 16000 or redact(command) != command:
                    return False
                if session_id in self.session_approvals and session_command(command):
                    return True
                kind, payload = "approval", command
            run.approval = asyncio.get_running_loop().create_future()
            run.approval_id = uuid.uuid4().hex
            run.command = command
            run.questions = questions
            try:
                with self.db() as db:
                    self._append(db, session_id, kind, payload)
                # An approval may be requested while the user is away. Keep it
                # pending until the user decides or the run is stopped.
                if kind == "approval":
                    return await run.approval
                return await asyncio.wait_for(run.approval, timeout=90)
            except TimeoutError:
                return None
            finally:
                run.approval = None
                run.approval_id = None
                run.command = None
                run.questions = None
                with self.db() as db:
                    self._append(db, session_id, kind + "_result", "")

        status = "failed"
        try:
            runner_state = self.state_dir / "agents" / session_id
            runner_state.mkdir(parents=True, mode=0o700, exist_ok=True)
            if not run.stop.is_set():
                options = {"images": images} if images else {}
                if session["channel"] == "responses":
                    options["connection"] = connection
                await run_agent(session, project, prompt, allow_tools, models, emit, run.stop, runner_state,
                                approve=approve, **options)
            status = "completed"
        except asyncio.CancelledError:
            status = "stopped"
            raise
        except Exception:
            if not run.stop.is_set():
                hint = ("请检查 Responses API 连接、额度及模型。" if session["channel"] == "responses"
                        else "请检查 Codex 登录、模型及工作区权限。")
                await emit("error", f"Codex 未能完成任务。{hint}")
        finally:
            for kind, suffix in buffered.items():
                store(kind, "[redacted]" if len(suffix) >= 4 else suffix)
            status = "stopped" if run.stop.is_set() else status
            with self.db() as db:
                db.execute("UPDATE workroom_session SET status = ? WHERE id = ?", (status, session_id))
                self._append(db, session_id, "status", status)
            self.active.pop(session_id, None)

    def _pending_interaction(self, session_id, interaction_id):
        self.session(session_id)
        run = self.active.get(session_id)
        if (not run or not run.approval or run.approval.done() or run.stop.is_set()
                or interaction_id != run.approval_id):
            raise HTTPException(409, "本次请求已结束")
        return run

    def approve(self, session_id: str, request: Approval):
        run = self._pending_interaction(session_id, request.id)
        if not run.command or (request.remember and (not request.allow or not session_command(run.command))):
            raise HTTPException(409, "Workroom approval does not allow this decision")
        if request.remember:
            self.session_approvals.add(session_id)
        run.approval.set_result(request.allow)
        return {"ok": True}

    def answer(self, session_id: str, request: Answer):
        run = self._pending_interaction(session_id, request.id)
        questions = {question["id"]: question for question in run.questions or ()}
        if (not questions or questions.keys() != request.answers.keys()
                or any(not value.strip() or len(value) > 4000 or (
                    questions[key]["options"] and not questions[key]["other"]
                    and value not in {option["label"] for option in questions[key]["options"]}
                ) for key, value in request.answers.items())):
            raise HTTPException(422, "请回答本轮的所有问题")
        run.approval.set_result(request.answers)
        return {"ok": True}

    def stop(self, session_id: str):
        session = self.session(session_id)
        run = self.active.get(session_id)
        if run and not run.stop.is_set():
            with self.db() as db:
                db.execute("UPDATE workroom_session SET status = 'stopping' WHERE id = ?", (session_id,))
                self._append(db, session_id, "status", "stopping")
            run.stop.set()
            if run.approval and not run.approval.done():
                run.approval.set_result(None)
        return {"status": "stopping" if run else session["status"]}

    async def shutdown(self):
        runs = list(self.active.items())
        for session_id, _ in runs:
            self.stop(session_id)
        tasks = [run.task for _, run in runs if run.task]
        if tasks:
            _, pending = await asyncio.wait(tasks, timeout=5)
            for task in pending:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)

    async def stream(self, session_id: str, after: int):
        clock = asyncio.get_running_loop().time
        next_keepalive = clock()
        while True:
            batch = self._events(session_id, after, 250)
            for event in batch:
                after = event["id"]
                yield f"id: {after}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
            session = self.session(session_id)
            if session["status"] not in {"running", "stopping"} and after >= session["cursor"]:
                return
            if not batch:
                if clock() >= next_keepalive:
                    yield ": keepalive\n\n"
                    next_keepalive = clock() + 15
                await asyncio.sleep(0.25)

    @contextmanager
    def _open_project_path(self, session_id: str, path: str, *, file: bool):
        project = self.project(session_id)
        parts = path.split("/") if path else []
        if ((file and not parts) or any(
            not part or "\\" in part or "\0" in part or _private_name(part) for part in parts
        ) or self.is_private(project.joinpath(*parts))):
            raise _unavailable()
        fd = None
        try:
            directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            fd = os.open(project, directory_flags)
            for i, part in enumerate(parts):
                flags = (
                    os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                    if file and i == len(parts) - 1 else directory_flags
                )
                child_fd = os.open(part, flags, dir_fd=fd)
                os.close(fd)
                fd = child_fd
            yield project.joinpath(*parts), fd
        except OSError:
            raise _unavailable() from None
        finally:
            if fd is not None:
                os.close(fd)

    def files(self, session_id: str, path: str) -> dict:
        entries = []
        with self._open_project_path(session_id, path, file=False) as (directory, fd), os.scandir(fd) as listing:
            for entry in islice(listing, 2000):
                if _private_name(entry.name) or self.is_private(directory / entry.name):
                    continue
                is_dir = entry.is_dir(follow_symlinks=False)
                if not is_dir and not entry.is_file(follow_symlinks=False):
                    continue
                entries.append({"name": entry.name, "path": f"{path}/{entry.name}" if path else entry.name,
                                "directory": is_dir})
        entries.sort(key=lambda item: (not item["directory"], item["name"].casefold()))
        return {"path": path, "entries": entries}

    def file(self, session_id: str, path: str) -> dict:
        with self._open_project_path(session_id, path, file=True) as (_, fd):
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise _unavailable()
            if info.st_size <= PREVIEW_BYTES:
                with os.fdopen(os.dup(fd), "rb") as preview:
                    content = preview.read(PREVIEW_BYTES + 1)
                if len(content) <= PREVIEW_BYTES and b"\0" not in content:
                    try:
                        text = content.decode("utf-8")
                    except UnicodeError:
                        pass
                    else:
                        return {"path": path, "text": text, "preview": True}
        return {"path": path, "text": "", "preview": False}


def workroom_router(workroom: Workroom) -> APIRouter:
    router = APIRouter(prefix="/relay/workroom")

    @router.get("/bootstrap")
    async def bootstrap():
        return await workroom.bootstrap()

    @router.get("/responses/models")
    async def response_models():
        return await workroom.response_models()

    @router.post("/responses/models")
    async def save_responses(request: ResponsesSettings):
        return await workroom.save_responses(request)

    @router.post("/sessions")
    async def create(request: SessionCreate):
        return await workroom.create(request)

    @router.get("/sessions/{session_id}")
    async def detail(session_id: str, after: int = Query(default=0, ge=0)):
        return workroom.detail(session_id, after)

    @router.patch("/sessions/{session_id}")
    async def update(session_id: str, request: SessionUpdate):
        return await workroom.update(session_id, request)

    @router.delete("/sessions/{session_id}")
    async def delete(session_id: str):
        return workroom.delete(session_id)

    @router.post("/sessions/{session_id}/images/chunk")
    async def upload_image(session_id: str, request: Request):
        workroom.project(session_id)
        store = workroom.image_store(session_id)
        content = bytearray()
        async for chunk in request.stream():
            if len(content) + len(chunk) > 180_000:
                raise HTTPException(413, "图片分块过大")
            content.extend(chunk)
        try:
            payload = json.loads(content)
            if payload["type"] not in IMAGE_TYPES:
                raise ValueError("Unsupported image type")
            data = base64.b64decode(payload["data"], validate=True)
            result = store.upload_image_chunk(payload["id"], payload["offset"], payload["total"],
                                              payload["name"], payload["type"], data)
            asyncio.get_running_loop().call_later(600, store.expire_image_chunk, payload["id"])
            if "url" in result:
                return {"name": result["url"].rsplit("/", 1)[-1]}
            return result
        except (ValueError, TypeError, KeyError, binascii.Error):
            raise HTTPException(400, "无效的图片分块") from None

    @router.delete("/sessions/{session_id}/images/chunk/{upload_id}", status_code=204)
    async def cancel_image_upload(session_id: str, upload_id: str):
        workroom.image_store(session_id).pending_images.pop(upload_id, None)
        return Response(status_code=204)

    @router.get("/sessions/{session_id}/images/{name}")
    def read_image(session_id: str, name: str):
        path, mime = workroom.image_store(session_id).read(name)
        if mime not in IMAGE_TYPES:
            raise HTTPException(404, "图片不存在")
        return FileResponse(path, media_type=mime, headers={"Cache-Control": "private, no-store",
                                                           "X-Content-Type-Options": "nosniff"})

    @router.post("/sessions/{session_id}/prompt")
    async def prompt(session_id: str, request: Prompt):
        return await workroom.prompt(session_id, request)

    @router.post("/sessions/{session_id}/stop")
    async def stop(session_id: str):
        return workroom.stop(session_id)

    @router.post("/sessions/{session_id}/answer")
    async def answer(session_id: str, request: Answer):
        return workroom.answer(session_id, request)

    @router.post("/sessions/{session_id}/approval")
    async def approve(session_id: str, request: Approval):
        return workroom.approve(session_id, request)

    @router.get("/sessions/{session_id}/events")
    async def events(session_id: str, after: int = Query(default=0, ge=0, le=2**63 - 1)):
        workroom.session(session_id)
        return StreamingResponse(workroom.stream(session_id, after), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    @router.get("/sessions/{session_id}/files")
    async def files(session_id: str, path: str = Query(default="", max_length=1000)):
        return workroom.files(session_id, path)

    @router.get("/sessions/{session_id}/file")
    async def file(session_id: str, path: str = Query(min_length=1, max_length=1000)):
        return workroom.file(session_id, path)

    return router
