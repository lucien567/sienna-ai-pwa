"""Small file-backed avatar collection, separate from chat and memory data."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from threading import Lock
from uuid import uuid4

from fastapi import HTTPException


OWNERS = ("sienna", "lucien")
AVATAR_ID = re.compile(r"^[a-f0-9]{32}$")
IMAGE_TYPES = {
    ".jpg": "image/jpeg",
    ".png": "image/png",
    ".webp": "image/webp",
}


def _image_extension(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    raise HTTPException(status_code=415, detail="avatar must be PNG, JPEG or WebP")


class AvatarStore:
    def __init__(self, root: str | Path, max_bytes: int = 5 * 1024 * 1024):
        self.root = Path(root)
        self.index_path = self.root / "avatars.json"
        self.max_bytes = max_bytes
        self._lock = Lock()

    @staticmethod
    def _empty() -> dict[str, dict[str, object]]:
        return {owner: {"current_id": "", "items": []} for owner in OWNERS}

    @staticmethod
    def _owner(owner: str) -> str:
        if owner not in OWNERS:
            raise HTTPException(status_code=404, detail="avatar owner not found")
        return owner

    def _load(self) -> dict[str, dict[str, object]]:
        if not self.index_path.is_file():
            return self._empty()
        payload = json.loads(self.index_path.read_text(encoding="utf-8"))
        result = self._empty()
        for owner in OWNERS:
            profile = payload.get(owner, {}) if isinstance(payload, dict) else {}
            items = profile.get("items", []) if isinstance(profile, dict) else []
            result[owner] = {
                "current_id": str(profile.get("current_id") or ""),
                "items": [item for item in items if isinstance(item, dict)],
            }
        return result

    def _save(self, payload: dict[str, dict[str, object]]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        temporary = self.root / f".{uuid4().hex}.tmp"
        temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, self.index_path)

    @staticmethod
    def _public(payload: dict[str, dict[str, object]]) -> dict[str, dict[str, object]]:
        return {
            owner: {
                "current_id": profile["current_id"],
                "items": [dict(item) for item in profile["items"]],
            }
            for owner, profile in payload.items()
        }

    def list(self) -> dict[str, dict[str, object]]:
        with self._lock:
            return self._public(self._load())

    def add(self, owner: str, data: bytes) -> dict[str, dict[str, object]]:
        owner = self._owner(owner)
        if not data:
            raise HTTPException(status_code=400, detail="avatar is empty")
        if len(data) > self.max_bytes:
            raise HTTPException(status_code=413, detail="avatar is too large")
        extension = _image_extension(data)
        avatar_id = uuid4().hex
        filename = f"{avatar_id}{extension}"
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / filename
        with path.open("xb") as stream:
            stream.write(data)
        try:
            with self._lock:
                payload = self._load()
                profile = payload[owner]
                profile["items"].append({
                    "id": avatar_id,
                    "url": f"/relay/avatars/{avatar_id}",
                    "created_at": datetime.now(timezone.utc).isoformat(),
                })
                profile["current_id"] = avatar_id
                self._save(payload)
                return self._public(payload)
        except Exception:
            path.unlink(missing_ok=True)
            raise

    def set_current(self, owner: str, avatar_id: str) -> dict[str, dict[str, object]]:
        owner = self._owner(owner)
        with self._lock:
            payload = self._load()
            if not any(item.get("id") == avatar_id for item in payload[owner]["items"]):
                raise HTTPException(status_code=404, detail="avatar not found")
            payload[owner]["current_id"] = avatar_id
            self._save(payload)
            return self._public(payload)

    def delete(self, owner: str, avatar_id: str) -> dict[str, dict[str, object]]:
        owner = self._owner(owner)
        with self._lock:
            payload = self._load()
            profile = payload[owner]
            item = next((item for item in profile["items"] if item.get("id") == avatar_id), None)
            if item is None:
                raise HTTPException(status_code=404, detail="avatar not found")
            profile["items"] = [item for item in profile["items"] if item.get("id") != avatar_id]
            if profile["current_id"] == avatar_id:
                profile["current_id"] = profile["items"][-1]["id"] if profile["items"] else ""
            self._save(payload)
            for extension in IMAGE_TYPES:
                (self.root / f"{avatar_id}{extension}").unlink(missing_ok=True)
            return self._public(payload)

    def read(self, avatar_id: str) -> tuple[Path, str]:
        if not AVATAR_ID.fullmatch(avatar_id):
            raise HTTPException(status_code=404, detail="avatar not found")
        for extension, mime in IMAGE_TYPES.items():
            path = self.root / f"{avatar_id}{extension}"
            if path.is_file():
                return path, mime
        raise HTTPException(status_code=404, detail="avatar not found")
