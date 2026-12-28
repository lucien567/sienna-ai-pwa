import tempfile
import io
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from PIL import Image

from server.attachments import AttachmentStore


class AttachmentStoreTest(unittest.TestCase):
    def test_chat_uploads_resize_once_while_other_uploads_preserve_original(self):
        self.store.max_bytes = 1024 * 1024
        source = io.BytesIO()
        Image.new("RGB", (1600, 800), "red").save(source, format="PNG")
        original = source.getvalue()
        untouched = self.store.upload("edit.png", "image/png", original)
        self.assertEqual(self.store.resolve([untouched])[0]["mime"], "image/png")
        self.assertEqual(Path(self.store.resolve([untouched])[0]["path"]).read_bytes(), original)
        uploaded = self.store.upload_image_chunk("e" * 32, 0, len(original), "chat.png", "image/png", original, purpose="chat")
        resolved = self.store.resolve([uploaded])[0]
        self.assertEqual(resolved["mime"], "image/jpeg")
        with Image.open(resolved["path"]) as result:
            self.assertEqual(result.size, (1024, 512))
        self.assertEqual(uploaded["size"], Path(resolved["path"]).stat().st_size)
        self.assertEqual(self.store.upload_image_chunk("e" * 32, 0, len(original), "chat.png", "image/png", original, purpose="chat"), uploaded)
        with self.assertRaises(HTTPException):
            self.store.upload_image_chunk("e" * 32, 0, len(original), "chat.png", "image/png", original)

    def test_invalid_chat_image_does_not_create_a_file(self):
        with self.assertRaises(HTTPException) as error:
            self.store.upload("invalid.png", "image/png", b"1234", purpose="chat")
        self.assertEqual(error.exception.status_code, 400)
        self.assertEqual(list(self.root.iterdir()), [])

    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary_directory.name)
        self.store = AttachmentStore(self.root, max_bytes=4)

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_upload_read_resolve_and_delete(self):
        uploaded = self.store.upload("tiny.png", "image/png", b"1234")

        self.assertEqual(uploaded["name"], "tiny.png")
        self.assertEqual(uploaded["kind"], "image")
        stored_name = uploaded["url"].removeprefix("/relay/uploads/")
        path, mime = self.store.read(stored_name)
        self.assertEqual(path.read_bytes(), b"1234")
        self.assertEqual(mime, "image/png")

        resolved = self.store.resolve([uploaded])
        self.assertEqual(resolved[0]["path"], str(path))
        self.assertEqual(resolved[0]["size"], 4)

        self.store.delete_urls([uploaded["url"]])
        self.assertFalse(path.exists())

    def test_rejects_empty_oversized_and_unsafe_files(self):
        for data, detail in [(b"", "file is empty"), (b"12345", "body too large")]:
            with self.subTest(detail=detail), self.assertRaises(HTTPException) as error:
                self.store.upload("file.txt", "text/plain", data)
            self.assertEqual(error.exception.status_code, 400 if not data else 413)
            self.assertEqual(error.exception.detail, detail)

        with self.assertRaises(HTTPException) as error:
            self.store.read("../secret.txt")
        self.assertEqual(error.exception.status_code, 404)

        with self.assertRaises(HTTPException) as error:
            self.store.resolve([{"url": "/relay/uploads/../secret.txt"}])
        self.assertEqual(error.exception.status_code, 400)

    def test_gif_is_resolved_as_an_image(self):
        uploaded = self.store.upload("animation.gif", "image/gif", b"GIF8")
        self.assertEqual(uploaded["kind"], "image")
        self.assertEqual(self.store.resolve([uploaded])[0]["mime"], "image/gif")

    def test_image_chunks_require_order_and_preserve_original(self):
        upload_id = "a" * 32
        self.assertEqual(self.store.upload_image_chunk(upload_id, 0, 4, "x.jpg", "image/jpeg", b"12"), {"received": 2})
        with self.assertRaises(HTTPException):
            self.store.upload_image_chunk(upload_id, 3, 4, "x.jpg", "image/jpeg", b"4")
        self.assertEqual(list(self.root.iterdir()), [])
        result = self.store.upload_image_chunk(upload_id, 2, 4, "x.jpg", "image/jpeg", b"34")
        path, mime = self.store.read(result["url"].removeprefix("/relay/uploads/"))
        self.assertEqual(path.read_bytes(), b"1234")
        self.assertEqual(mime, "image/jpeg")
        self.assertEqual(self.store.pending_images, {})

    def test_abandoned_image_chunks_expire(self):
        with patch("server.attachments.time.monotonic", return_value=1):
            self.store.upload_image_chunk("b" * 32, 0, 4, "x.jpg", "image/jpeg", b"12")
        with patch("server.attachments.time.monotonic", return_value=602):
            self.store.expire_image_chunk("b" * 32)
        self.assertEqual(self.store.pending_images, {})
        self.assertEqual(list(self.root.iterdir()), [])

    def test_repeating_acknowledged_chunks_does_not_duplicate_or_corrupt_image(self):
        upload_id = "c" * 32
        first = self.store.upload_image_chunk(upload_id, 0, 4, "x.jpg", "image/jpeg", b"12")
        self.assertEqual(self.store.upload_image_chunk(upload_id, 0, 4, "x.jpg", "image/jpeg", b"12"), first)
        with self.assertRaises(HTTPException):
            self.store.upload_image_chunk(upload_id, 0, 4, "x.jpg", "image/jpeg", b"XX")
        final = self.store.upload_image_chunk(upload_id, 2, 4, "x.jpg", "image/jpeg", b"34")
        self.assertEqual(self.store.upload_image_chunk(upload_id, 2, 4, "x.jpg", "image/jpeg", b"34"), final)
        with self.assertRaises(HTTPException):
            self.store.upload_image_chunk(upload_id, 2, 4, "x.jpg", "image/jpeg", b"XX")
        self.assertEqual(len(list(self.root.iterdir())), 1)
        path, _ = self.store.read(final["url"].removeprefix("/relay/uploads/"))
        self.assertEqual(path.read_bytes(), b"1234")

    def test_completed_chunk_receipt_expires_without_deleting_image(self):
        with patch("server.attachments.time.monotonic", return_value=1):
            result = self.store.upload_image_chunk("d" * 32, 0, 2, "x.jpg", "image/jpeg", b"12")
        with patch("server.attachments.time.monotonic", return_value=602):
            self.store.expire_image_chunk("d" * 32)
        self.assertEqual(self.store.completed_image_chunks, {})
        path, _ = self.store.read(result["url"].removeprefix("/relay/uploads/"))
        self.assertEqual(path.read_bytes(), b"12")

    def test_multiple_images_are_not_silently_truncated(self):
        uploaded = [self.store.upload(f"{index}.png", "image/png", b"1234") for index in range(5)]
        self.assertEqual(len(self.store.resolve(uploaded)), 5)
        with self.assertRaises(HTTPException):
            self.store.resolve(uploaded * 4)


if __name__ == "__main__":
    unittest.main()
