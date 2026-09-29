"""FastAPI host for the incremental AionsHome migration."""

import json

from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from server.codex_chat import stream_chat_events


app = FastAPI(title="Sienna × Lucien Home")


@app.get("/health")
async def health() -> dict[str, object]:
    return {"ok": True, "service": "sienna-lucien-home"}


class ChatRequest(BaseModel):
    message: str = Field(max_length=20_000)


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
