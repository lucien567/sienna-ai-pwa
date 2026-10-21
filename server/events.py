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
    queue: asyncio.Queue[str | object] = field(default_factory=asyncio.Queue)


class EventHub:
    def __init__(self, heartbeat_seconds: float = 20) -> None:
        self.heartbeat_seconds = heartbeat_seconds
        self._subscriptions: set[_Subscription] = set()

    @property
    def active_subscribers(self) -> int:
        return len(self._subscriptions)

    async def stream(self, conversation_id: str) -> AsyncIterator[str]:
        subscription = _Subscription(conversation_id)
        self._subscriptions.add(subscription)
        try:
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
            if subscription.conversation_id == conversation_id:
                subscription.queue.put_nowait(frame)
                delivered += 1
        return {
            "active_subscribers": len(self._subscriptions),
            "delivered": delivered,
        }
