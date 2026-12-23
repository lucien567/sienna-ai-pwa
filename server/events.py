"""In-process SSE subscriptions for the FastAPI chat backend."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import AsyncIterator


_CLOSE = object()


@dataclass(eq=False)
class _Subscription:
    conversation_id: str
    resume: bool = False
    queue: asyncio.Queue[str | object] = field(default_factory=asyncio.Queue)


class EventHub:
    def __init__(self, heartbeat_seconds: float = 20) -> None:
        self.active = {}
        self.waiting = {}
        self.heartbeat_seconds = heartbeat_seconds
        self._subscriptions: set[_Subscription] = set()

    @property
    def active_subscribers(self) -> int:
        return len(self._subscriptions)

    async def stream(self, conversation_id: str, resume=False) -> AsyncIterator[str]:
        subscription = _Subscription(conversation_id, resume)
        self._subscriptions.add(subscription)
        try:
            if resume:
                snapshot = {"active": self.active.get(conversation_id),
                            "waiting": list(self.waiting.get(conversation_id, {}).values())}
                yield f"event: reply_snapshot\ndata: {json.dumps(snapshot, ensure_ascii=False)}\n\n"
            else:
                yield "event: ping\ndata: {}\n\n"
            while True:
                try:
                    item = await asyncio.wait_for(
                        subscription.queue.get(),
                        timeout=self.heartbeat_seconds,
                    )
                except TimeoutError:
                    yield "event: ping\ndata: {}\n\n"
                    continue
                if item is _CLOSE:
                    return
                yield str(item)
        finally:
            self._subscriptions.discard(subscription)

    def queue_changed(self, conversation_id):
        waiting = self.waiting.get(conversation_id)
        if not waiting:
            self.waiting.pop(conversation_id, None)
        self.publish_event(conversation_id, "reply_queue", {"waiting": list((waiting or {}).values())})

    def reply_status(self, conversation_id, message_id, status):
        if conversation_id.startswith("reading-"):
            return
        if status:
            active = self.active.setdefault(conversation_id, {"message_id": message_id, "sequence": 0, "delta": ""})
            active["status"] = status
        else:
            self.active.pop(conversation_id, None)
        self.publish_event(conversation_id, "reply_status", {"message_id": message_id, "status": status})

    def publish_message(
        self,
        conversation_id: str,
        message: dict[str, object],
    ) -> dict[str, int]:
        frame = f"data: {json.dumps(message, ensure_ascii=False)}\n\n"
        return self._publish(conversation_id, frame)

    def publish_event(
        self,
        conversation_id: str,
        name: str,
        data: dict[str, object],
    ) -> dict[str, int]:
        active = self.active.get(conversation_id)
        if name == "reply_delta" and active and active["message_id"] == data["message_id"]:
            active["sequence"] = data["sequence"]
            active["delta"] += data["delta"]
        frame = f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
        return self._publish(conversation_id, frame)

    def close_conversation(self, conversation_id: str) -> dict[str, int]:
        result = self._publish(
            conversation_id,
            "event: conversation_deleted\ndata: {}\n\n",
        )
        for subscription in tuple(self._subscriptions):
            if subscription.conversation_id == conversation_id:
                subscription.queue.put_nowait(_CLOSE)
        return result

    def _publish(self, conversation_id: str, frame: str) -> dict[str, int]:
        delivered = 0
        for subscription in tuple(self._subscriptions):
            if not subscription.resume and frame.startswith(("event: reply_status", "event: reply_queue")):
                continue
            if subscription.conversation_id == conversation_id:
                subscription.queue.put_nowait(frame)
                delivered += 1
        return {
            "active_subscribers": len(self._subscriptions),
            "delivered": delivered,
        }
