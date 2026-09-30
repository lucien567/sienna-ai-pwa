"""Small stdlib clients for local memory and the remaining Node executors."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Awaitable, Callable
from pathlib import Path
from urllib.request import Request, urlopen


RequestJson = Callable[..., Awaitable[dict[str, object]]]


async def request_json(
    url: str,
    method: str = "GET",
    body: dict[str, object] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 8,
) -> dict[str, object]:
    def send() -> dict[str, object]:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        request = Request(
            url,
            data=data,
            method=method,
            headers={
                **({"Content-Type": "application/json"} if data is not None else {}),
                **(headers or {}),
            },
        )
        with urlopen(request, timeout=timeout) as response:
            result = json.loads(response.read().decode("utf-8") or "{}")
        if not isinstance(result, dict):
            raise RuntimeError("internal service returned invalid JSON")
        return result

    return await asyncio.to_thread(send)


class MemoryService:
    def __init__(
        self,
        base_url: str,
        token: str,
        home_files: list[Path],
        shared_file: Path | None,
        request: RequestJson = request_json,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.home_files = home_files
        self.shared_file = shared_file
        self.request = request

    @property
    def headers(self) -> dict[str, str]:
        if not self.token:
            raise RuntimeError("DYNAMIC_MIND_TOKEN is required")
        return {"Authorization": f"Bearer {self.token}"}

    async def read_now(self) -> str:
        result = await self.request(
            f"{self.base_url}/v1/now",
            headers=self.headers,
        )
        return str(result.get("text") or "").strip() if result.get("ok") else ""

    async def read_home(self) -> str:
        def read() -> str:
            return "\n\n".join(
                f"## {path.name}\n{path.read_text(encoding='utf-8')}"
                for path in self.home_files
            )

        return await asyncio.to_thread(read)

    async def read_shared(self) -> str:
        if self.shared_file is None:
            return ""
        return await asyncio.to_thread(self.shared_file.read_text, encoding="utf-8")

    async def read_ob(self) -> str:
        return (await self._tool("breath", {}))[:6_000]

    async def hold(self, content: str) -> None:
        await self._tool(
            "hold",
            {
                "content": content,
                "meaning": "Sienna explicitly asked Lucien to remember this in their private PWA.",
                "tags": "sienna-pwa,explicit",
                "importance": 7,
            },
        )

    async def record(self, event: dict[str, object]) -> None:
        await self.request(
            f"{self.base_url}/v1/conversation-event",
            method="POST",
            headers=self.headers,
            body={
                "event_id": event["event_id"],
                "session_id": event["session_id"],
                "exchange": (
                    f"她说：{str(event['user_text'])[:600]}\n"
                    f"他回：{str(event['assistant_text'])[:900]}"
                ),
            },
        )

    async def _tool(self, name: str, arguments: dict[str, object]) -> str:
        result = await self.request(
            f"{self.base_url}/mcp",
            method="POST",
            timeout=30,
            headers={
                **self.headers,
                "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": "2025-06-18",
            },
            body={
                "jsonrpc": "2.0",
                "id": time.time_ns(),
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            },
        )
        if result.get("error"):
            raise RuntimeError(str(result["error"]))
        response = result.get("result")
        if not isinstance(response, dict):
            return ""
        content = response.get("content")
        if response.get("isError"):
            raise RuntimeError("Ombre Brain tool failed")
        if not isinstance(content, list):
            return ""
        return "\n".join(
            str(item.get("text"))
            for item in content
            if isinstance(item, dict) and item.get("text")
        )


class NodeExecutor:
    def __init__(
        self,
        base_url: str,
        secret: str,
        request: RequestJson = request_json,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.secret = secret
        self.request = request

    @property
    def headers(self) -> dict[str, str]:
        if not self.secret:
            raise RuntimeError("SIENNA_INTERNAL_SECRET is required")
        return {"X-Sienna-Internal": self.secret}

    async def available_providers(self) -> set[str]:
        result = await self.request(
            f"{self.base_url}/providers",
            headers=self.headers,
        )
        providers = result.get("providers")
        return {str(item) for item in providers} if isinstance(providers, list) else set()

    async def execute(self, job: dict[str, object]) -> dict[str, object]:
        return await self.request(
            f"{self.base_url}/provider/reply",
            method="POST",
            body=job,
            headers=self.headers,
            timeout=125,
        )

    async def notify_reply(self, message_id: int) -> None:
        await self.request(
            f"{self.base_url}/push/reply",
            method="POST",
            body={"message_id": message_id},
            headers=self.headers,
        )
