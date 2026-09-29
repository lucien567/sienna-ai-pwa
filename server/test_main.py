import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from server.attachments import AttachmentStore
from server.main import (
    app,
    delete_conversation,
    download_attachment,
    health,
    resolve_attachments,
    upload_attachment,
)
from server.storage import ChatStorage


class HealthTest(unittest.IsolatedAsyncioTestCase):
    async def test_health(self):
        self.assertIn("/health", {route.path for route in app.routes})
        self.assertEqual(
            await health(),
            {"ok": True, "service": "sienna-lucien-home"},
        )


class FakeRequest:
    def __init__(self, content: bytes, content_type: str):
        self.content = content
        self.headers = {"content-type": content_type}

    async def body(self) -> bytes:
        return self.content


class AttachmentRouteTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        root = Path(self.temporary_directory.name)
        self.storage = ChatStorage(root / "relay.db")
        self.attachments = AttachmentStore(root / "uploads", max_bytes=4)
        self.storage_patch = patch("server.main.storage", self.storage)
        self.attachments_patch = patch("server.main.attachment_store", self.attachments)
        self.storage_patch.start()
        self.attachments_patch.start()

    def tearDown(self):
        self.attachments_patch.stop()
        self.storage_patch.stop()
        self.temporary_directory.cleanup()

    async def test_upload_download_resolve_and_conversation_cleanup(self):
        uploaded = await upload_attachment(FakeRequest(b"1234", "image/png"), "tiny.png")
        stored_name = uploaded["url"].removeprefix("/relay/uploads/")

        downloaded = download_attachment(stored_name)
        self.assertEqual(Path(downloaded.path).read_bytes(), b"1234")
        self.assertEqual(downloaded.media_type, "image/png")

        resolved = resolve_attachments([uploaded])
        self.assertTrue(Path(resolved[0]["path"]).is_file())

        self.storage.bind_conversation("other", "codex", "codex")
        self.storage.save_message("other", "sienna", "codex", "user", "附件", [uploaded])
        self.assertEqual(await delete_conversation("other"), {"ok": True})
        self.assertFalse(Path(downloaded.path).exists())


if __name__ == "__main__":
    unittest.main()
