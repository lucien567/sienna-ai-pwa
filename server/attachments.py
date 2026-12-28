"""Local attachment ownership for the FastAPI backend."""

from pathlib import Path
import hashlib
import re
import time
from uuid import uuid4

from fastapi import HTTPException
from PIL import Image

from server.image_input import prepare_chat_image_bytes


MIME = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".md": "text/markdown",
}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
STORED_NAME = re.compile(r"^[a-f0-9-]+(?:\.[a-z0-9]{1,10})?$", re.IGNORECASE)
UPLOAD_URL = re.compile(r"^/relay/uploads/([a-f0-9-]+(?:\.[a-z0-9]{1,10})?)$", re.IGNORECASE)


class AttachmentStore:
    def __init__(self, root: str | Path, max_bytes: int = 50 * 1024 * 1024):
        self.root = Path(root)
        self.max_bytes = max_bytes
        self.pending_images = {}
        self.completed_image_chunks = {}

    def upload_image_chunk(self, upload_id: str, offset: int, total: int, name: str, mime: str, data: bytes, *, purpose="original"):
        if purpose not in ("original", "chat"):
            raise HTTPException(status_code=400, detail="invalid upload purpose")
        now = time.monotonic()
        self.pending_images = {key: value for key, value in self.pending_images.items() if now - value["updated"] < 600}
        if not re.fullmatch(r"[0-9a-f]{32}", upload_id) or type(offset) is not int or type(total) is not int:
            raise HTTPException(status_code=400, detail="invalid upload")
        if not 0 < total <= self.max_bytes or not 0 <= offset < total or not 0 < len(data) <= 128 * 1024 or offset + len(data) > total:
            raise HTTPException(status_code=400, detail="invalid image chunk")
        if mime not in {"image/jpeg", "image/png", "image/webp", "image/gif"} or not isinstance(name, str) or not 0 < len(name) <= 120:
            raise HTTPException(status_code=400, detail="invalid image metadata")
        self.completed_image_chunks = {key: value for key, value in self.completed_image_chunks.items() if now - value["updated"] < 600}
        completed = self.completed_image_chunks.get(upload_id)
        if completed is not None:
            if (completed["name"], completed["mime"], completed["total"], completed["offset"], completed["digest"], completed["purpose"]) != (name, mime, total, offset, hashlib.sha256(data).digest(), purpose):
                raise HTTPException(status_code=409, detail="unexpected image chunk")
            return completed["result"]
        pending = self.pending_images.get(upload_id)
        if pending is None:
            if offset != 0 or len(self.pending_images) >= 4:
                raise HTTPException(status_code=409, detail="upload unavailable")
            pending = {"name": name, "mime": mime, "total": total, "purpose": purpose, "data": bytearray(), "updated": now}
            self.pending_images[upload_id] = pending
        if (pending["name"], pending["mime"], pending["total"], pending["purpose"]) != (name, mime, total, purpose):
            raise HTTPException(status_code=409, detail="unexpected image chunk")
        if offset < len(pending["data"]) and offset + len(data) == len(pending["data"]) and pending["data"][offset:] == data:
            pending["updated"] = now
            return {"received": len(pending["data"])}
        if len(pending["data"]) != offset:
            raise HTTPException(status_code=409, detail="unexpected image chunk")
        pending["data"].extend(data)
        pending["updated"] = now
        if len(pending["data"]) == total:
            result = self.upload(name, mime, bytes(pending["data"]), purpose=purpose)
            del self.pending_images[upload_id]
            if len(self.completed_image_chunks) >= 256:
                oldest = min(self.completed_image_chunks, key=lambda key: self.completed_image_chunks[key]["updated"])
                del self.completed_image_chunks[oldest]
            self.completed_image_chunks[upload_id] = {"name": name, "mime": mime, "total": total, "offset": offset, "digest": hashlib.sha256(data).digest(), "purpose": purpose, "result": result, "updated": now}
            return result
        return {"received": len(pending["data"])}

    def expire_image_chunk(self, upload_id: str):
        pending = self.pending_images.get(upload_id)
        if pending is not None and time.monotonic() - pending["updated"] >= 600:
            del self.pending_images[upload_id]
        completed = self.completed_image_chunks.get(upload_id)
        if completed is not None and time.monotonic() - completed["updated"] >= 600:
            del self.completed_image_chunks[upload_id]

    def upload(self, original_name: str, content_type: str, data: bytes, *, purpose="original") -> dict[str, object]:
        name = Path(original_name).name[:120]
        if not name:
            raise HTTPException(status_code=400, detail="name is required")
        if not data:
            raise HTTPException(status_code=400, detail="file is empty")
        if len(data) > self.max_bytes:
            raise HTTPException(status_code=413, detail="body too large")

        content_type = content_type.split(";", 1)[0].lower()
        if purpose not in ("original", "chat"):
            raise HTTPException(status_code=400, detail="invalid upload purpose")
        if purpose == "chat" and content_type in {"image/jpeg", "image/png", "image/webp", "image/gif"}:
            try:
                data, content_type = prepare_chat_image_bytes(data, content_type)
            except (OSError, ValueError, Image.DecompressionBombError) as error:
                raise HTTPException(status_code=400, detail="invalid chat image") from error
        image_extension = {
            "image/png": ".png",
            "image/jpeg": ".jpg",
            "image/webp": ".webp",
            "image/gif": ".gif",
        }.get(content_type)
        original_extension = Path(name).suffix.lower()
        if not re.fullmatch(r"\.[a-z0-9]{1,10}", original_extension, re.IGNORECASE):
            original_extension = ""
        extension = image_extension or ("" if original_extension in IMAGE_EXTENSIONS else original_extension)
        stored_name = f"{uuid4()}{extension}"

        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / stored_name
        with path.open("xb") as file:
            file.write(data)
        stored_extension = path.suffix.lower()
        return {
            "url": f"/relay/uploads/{stored_name}",
            "name": name,
            "size": len(data),
            "mime": MIME.get(stored_extension, "application/octet-stream"),
            "kind": "image" if stored_extension in IMAGE_EXTENSIONS else "file",
        }

    def read(self, stored_name: str) -> tuple[Path, str]:
        if not STORED_NAME.fullmatch(stored_name):
            raise HTTPException(status_code=404, detail="not found")
        path = self.root / stored_name
        if not path.is_file():
            raise HTTPException(status_code=404, detail="not found")
        return path, MIME.get(path.suffix.lower(), "application/octet-stream")

    def resolve(self, items: object) -> list[dict[str, object]]:
        if not isinstance(items, list):
            return []
        if len(items) > 16:
            raise HTTPException(status_code=400, detail="too many attachments")

        resolved = []
        for item in items:
            match = UPLOAD_URL.fullmatch(item.get("url", "")) if isinstance(item, dict) else None
            if not match:
                raise HTTPException(status_code=400, detail="invalid attachment")
            try:
                path, mime = self.read(match.group(1))
            except HTTPException as error:
                raise HTTPException(status_code=400, detail="attachment not found") from error
            name = Path(str(item.get("name") or "attachment")).name[:120] or "attachment"
            resolved.append({
                "url": item["url"],
                "name": name,
                "size": path.stat().st_size,
                "mime": mime,
                "kind": "image" if path.suffix.lower() in IMAGE_EXTENSIONS else "file",
                "path": str(path),
            })
        return resolved

    def delete_urls(self, urls: list[str]) -> None:
        for url in urls:
            match = UPLOAD_URL.fullmatch(url) if isinstance(url, str) else None
            if not match:
                continue
            (self.root / match.group(1)).unlink(missing_ok=True)
