import asyncio
import json
import unittest

from server.events import EventHub


class EventHubTest(unittest.IsolatedAsyncioTestCase):
    async def test_messages_are_isolated_by_conversation(self):
        hub = EventHub(heartbeat_seconds=60)
        main = hub.stream("main")
        other = hub.stream("other")

        self.assertEqual(await anext(main), "event: ping\ndata: {}\n\n")
        self.assertEqual(await anext(other), "event: ping\ndata: {}\n\n")

        message = {"id": 7, "text": "只发给 main"}
        result = hub.publish_message("main", message)

        self.assertEqual(result, {"active_subscribers": 2, "delivered": 1})
        self.assertEqual(
            await anext(main),
            f"data: {json.dumps(message, ensure_ascii=False)}\n\n",
        )
        with self.assertRaises(asyncio.TimeoutError):
            await asyncio.wait_for(anext(other), timeout=0.01)

        await main.aclose()
        await other.aclose()

    async def test_deleted_conversation_closes_its_stream(self):
        hub = EventHub(heartbeat_seconds=60)
        stream = hub.stream("gone")
        await anext(stream)

        result = hub.close_conversation("gone")

        self.assertEqual(result, {"active_subscribers": 1, "delivered": 1})
        self.assertEqual(
            await anext(stream),
            "event: conversation_deleted\ndata: {}\n\n",
        )
        with self.assertRaises(StopAsyncIteration):
            await anext(stream)
        self.assertEqual(hub.active_subscribers, 0)

    async def test_named_memory_status_event_uses_the_same_conversation_scope(self):
        hub = EventHub(heartbeat_seconds=60)
        stream = hub.stream("main")
        await anext(stream)

        hub.publish_event("main", "memory_status", {"status": "written"})

        self.assertEqual(
            await anext(stream),
            'event: memory_status\ndata: {"status": "written"}\n\n',
        )
        await stream.aclose()

    async def test_client_disconnect_removes_subscription(self):
        hub = EventHub(heartbeat_seconds=60)
        stream = hub.stream("main")
        await anext(stream)
        self.assertEqual(hub.active_subscribers, 1)

        await stream.aclose()

        self.assertEqual(hub.active_subscribers, 0)


if __name__ == "__main__":
    unittest.main()
