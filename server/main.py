"""FastAPI host for the incremental AionsHome migration."""

import json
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


class EventPublish(BaseModel):
    conversation_id: str = Field(min_length=1, max_length=100)
    event: Literal["message", "conversation_deleted"] = "message"
    data: dict[str, object] = Field(default_factory=dict)


@app.post("/api/chat/stream")
async def chat(body: ChatRequest) -> StreamingResponse:
    prompt = await prepare_chat_prompt(body)

    async def generate():
        async for event in stream_chat_events(prompt):
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache"},
    )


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


@app.post("/internal/events/publish")
async def publish_event(body: EventPublish) -> dict[str, int]:
    if body.event == "conversation_deleted":
        return event_hub.close_conversation(body.conversation_id)
    return event_hub.publish_message(body.conversation_id, body.data)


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
