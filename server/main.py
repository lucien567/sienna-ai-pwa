"""FastAPI host for the incremental AionsHome migration."""

import logging
import os
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

from server.attachments import AttachmentStore
from server.codex_chat import build_model_input, stream_chat_events, summarize_context
from server.context_projection import project_context
from server.events import EventHub
from server.integrations import MemoryService, NodeExecutor
from server.replies import ReplyCoordinator, ReplyError
from server.storage import ChatStorage


_LOG = logging.getLogger(__name__)
_ROOT = Path(__file__).resolve().parents[1]
app = FastAPI(title="Sienna × Lucien Home")
storage = ChatStorage(
    Path(os.environ.get("SIENNA_DB_PATH") or _ROOT / "backend" / "relay.db")
)
attachment_store = AttachmentStore(
    Path(os.environ.get("SIENNA_UPLOAD_DIR") or _ROOT / "backend" / "uploads"),
    int(os.environ.get("SIENNA_MAX_UPLOAD_BYTES") or 10 * 1024 * 1024),
)
event_hub = EventHub()
_HOME_ROOT = os.environ.get("SIENNA_HOME")
memory_service = MemoryService(
    os.environ.get("XINCHAO_URL", "http://127.0.0.1:18110"),
    os.environ.get("DYNAMIC_MIND_TOKEN", ""),
    [
        Path(_HOME_ROOT) / relative
        for relative in (
            "01 记忆/短期记忆.md",
            "01 记忆/我们.md",
            "01 记忆/关于她.md",
            "01 记忆/我们是怎么相处的.md",
        )
    ] if _HOME_ROOT else [],
    Path(os.environ["SHARED_MEMORY_FILE"]) if os.environ.get("SHARED_MEMORY_FILE") else None,
)
node_executor = NodeExecutor(
    os.environ.get("SIENNA_NODE_INTERNAL_URL", "http://127.0.0.1:8787/internal"),
    os.environ.get("SIENNA_INTERNAL_SECRET", ""),
)


@app.get("/health")
async def health() -> dict[str, object]:
    return {"ok": True, "service": "sienna-lucien-home"}


class ChatRequest(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=100)
    current_message_id: int = Field(ge=1)
    home_memory: str = Field(default="", max_length=200_000)
    ob_memory: str = Field(default="", max_length=200_000)
    shared_memory: str = Field(default="", max_length=200_000)
    request_context: str = Field(default="", max_length=200_000)


class ConversationProvider(BaseModel):
    agent_id: str = Field(min_length=1, max_length=50)
    provider_id: str = Field(min_length=1, max_length=50)


class ConversationState(ConversationProvider):
    thread_id: str = Field(max_length=2_000)


class ConversationTitle(BaseModel):
    title: str = Field(min_length=1, max_length=120)


class MessageCreate(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=100)
    sender_id: str = Field(min_length=1, max_length=100)
    agent_id: str = Field(min_length=1, max_length=50)
    role: Literal["user", "assistant"]
    text: str = Field(max_length=100_000)
    attachments: list[dict[str, object]] = Field(default_factory=list, max_length=4)


class ReplySend(BaseModel):
    conversation_id: str = Field(default="main", min_length=1, max_length=100)
    sender_id: str = Field(default="sienna", min_length=1, max_length=100)
    agent_id: str = Field(default="codex", min_length=1, max_length=50)
    provider_id: str = Field(default="", max_length=50)
    text: str = Field(default="", max_length=100_000)
    attachments: list[dict[str, object]] = Field(default_factory=list, max_length=4)


class ConversationMutation(BaseModel):
    title: str | None = None
    provider_id: str | None = None


async def prepare_chat_prompt(body: ChatRequest) -> str:
    try:
        messages, context_state = storage.load_projection_inputs(
            body.conversation_id,
            body.current_message_id,
        )
    except LookupError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error

    projection = await project_context(messages, context_state, summarize_context)
    if projection.state_to_persist is not None:
        storage.save_context_state(body.conversation_id, projection.state_to_persist)
    return build_model_input(
        projection,
        {
            "home_memory": body.home_memory,
            "ob_memory": body.ob_memory,
            "shared_memory": body.shared_memory,
            "request_context": body.request_context,
        },
    )


async def collect_codex_reply(
    conversation_id: str,
    message_id: int,
    external: dict[str, str],
) -> str:
    prompt = await prepare_chat_prompt(
        ChatRequest(
            conversation_id=conversation_id,
            current_message_id=message_id,
            home_memory=external["home_memory"],
            ob_memory=external["ob_memory"],
            shared_memory=external["shared_memory"],
            request_context=external["request_context"],
        )
    )
    reply = ""
    succeeded = False
    async for event in stream_chat_events(prompt):
        if event.get("type") == "chunk" and isinstance(event.get("content"), str):
            reply += str(event["content"])
        elif event.get("type") == "done":
            succeeded = event.get("ok") is True
    if not succeeded or not reply.strip():
        raise RuntimeError("Codex returned no complete reply")
    return reply


reply_coordinator = ReplyCoordinator(
    storage,
    attachment_store,
    event_hub,
    memory_service,
    node_executor,
    collect_codex_reply,
)


@app.get("/internal/events/stream")
async def stream_events(conversation_id: str = Query(min_length=1, max_length=100)) -> StreamingResponse:
    return StreamingResponse(
        event_hub.stream(conversation_id),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "X-Accel-Buffering": "no",
        },
    )


@app.post("/internal/replies/send", status_code=202)
async def send_reply(body: ReplySend) -> dict[str, object]:
    try:
        message = await reply_coordinator.submit(
            body.conversation_id,
            body.sender_id,
            body.agent_id,
            body.provider_id,
            body.text,
            body.attachments,
        )
    except ReplyError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    return {"id": message["id"]}


@app.get("/internal/replies/busy")
async def reply_busy() -> dict[str, bool]:
    return {"busy": reply_coordinator.any_busy}


@app.patch("/internal/replies/conversations/{conversation_id}")
async def mutate_reply_conversation(
    conversation_id: str,
    body: ConversationMutation,
) -> dict[str, bool]:
    if (body.title is None) == (body.provider_id is None):
        raise HTTPException(status_code=400, detail="supply title or provider_id")
    try:
        if body.provider_id is not None:
            await reply_coordinator.switch_provider(conversation_id, body.provider_id)
        else:
            await reply_coordinator.rename_conversation(conversation_id, body.title or "")
    except ReplyError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    return {"ok": True}


@app.delete("/internal/replies/conversations/{conversation_id}")
async def delete_reply_conversation(conversation_id: str) -> dict[str, bool]:
    try:
        await reply_coordinator.delete_conversation(conversation_id)
    except ReplyError as error:
        raise HTTPException(status_code=error.status_code, detail=str(error)) from error
    return {"ok": True}


@app.get("/internal/storage/conversations")
async def list_conversations() -> list[dict[str, object]]:
    return storage.list_conversations()


@app.get("/internal/storage/conversations/{conversation_id}")
async def get_conversation(conversation_id: str) -> dict[str, object]:
    conversation = storage.get_conversation(conversation_id)
    if not conversation:
        raise HTTPException(status_code=404, detail="conversation not found")
    return conversation


@app.post("/internal/storage/conversations/{conversation_id}/bind")
async def bind_conversation(conversation_id: str, body: ConversationProvider) -> dict[str, bool]:
    storage.bind_conversation(conversation_id, body.agent_id, body.provider_id)
    return {"ok": True}


@app.put("/internal/storage/conversations/{conversation_id}/state")
async def save_conversation_state(conversation_id: str, body: ConversationState) -> dict[str, bool]:
    storage.save_conversation_state(
        conversation_id,
        body.thread_id,
        body.agent_id,
        body.provider_id,
    )
    return {"ok": True}


@app.put("/internal/storage/conversations/{conversation_id}/provider")
async def switch_conversation_provider(
    conversation_id: str,
    body: ConversationProvider,
) -> dict[str, bool]:
    storage.switch_provider(conversation_id, body.agent_id, body.provider_id)
    return {"ok": True}


@app.put("/internal/storage/conversations/{conversation_id}/title")
async def rename_conversation(conversation_id: str, body: ConversationTitle) -> dict[str, bool]:
    storage.rename_conversation(conversation_id, body.title)
    return {"ok": True}


@app.delete("/internal/storage/conversations/{conversation_id}")
async def delete_conversation(conversation_id: str) -> dict[str, object]:
    orphan_urls = storage.delete_conversation(conversation_id)
    try:
        attachment_store.delete_urls(orphan_urls)
    except OSError:
        _LOG.warning("Conversation attachment cleanup failed", exc_info=True)
    return {"ok": True}


@app.post("/internal/attachments/upload", status_code=201)
async def upload_attachment(request: Request, name: str = Query(min_length=1)) -> dict[str, object]:
    return attachment_store.upload(
        name,
        request.headers.get("content-type", "application/octet-stream"),
        await request.body(),
    )


@app.get("/internal/attachments/files/{stored_name}")
def download_attachment(stored_name: str) -> FileResponse:
    path, mime = attachment_store.read(stored_name)
    return FileResponse(path, media_type=mime)


@app.post("/internal/attachments/resolve")
def resolve_attachments(items: list[dict[str, object]]) -> list[dict[str, object]]:
    return attachment_store.resolve(items)


@app.get("/internal/storage/messages")
async def list_messages(
    conversation_id: str,
    since: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=500),
) -> list[dict[str, object]]:
    return storage.history(conversation_id, since, limit)


@app.get("/internal/storage/messages/before")
async def list_messages_before(
    conversation_id: str,
    before_id: int = Query(ge=1),
    limit: int = Query(default=200, ge=1, le=500),
) -> list[dict[str, object]]:
    return storage.history_before(conversation_id, before_id, limit)


@app.post("/internal/storage/messages")
async def save_message(body: MessageCreate) -> dict[str, object]:
    return storage.save_message(
        body.conversation_id,
        body.sender_id,
        body.agent_id,
        body.role,
        body.text,
        body.attachments,
    )
