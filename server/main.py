"""FastAPI host for the incremental AionsHome migration."""

import json
import os
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from server.codex_chat import stream_chat_events
from server.storage import ChatStorage


app = FastAPI(title="Sienna × Lucien Home")
storage = ChatStorage(
    Path(os.environ.get("SIENNA_DB_PATH") or Path(__file__).resolve().parents[1] / "backend" / "relay.db")
)


@app.get("/health")
async def health() -> dict[str, object]:
    return {"ok": True, "service": "sienna-lucien-home"}


class ChatRequest(BaseModel):
    message: str = Field(max_length=20_000)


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


@app.post("/api/chat/stream")
async def chat(body: ChatRequest) -> StreamingResponse:
    message = body.message.strip()
    if not message:
        raise HTTPException(status_code=422, detail="message must not be empty")

    async def generate():
        async for event in stream_chat_events(message):
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache"},
    )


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
    return {"ok": True, "orphan_attachment_urls": storage.delete_conversation(conversation_id)}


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
