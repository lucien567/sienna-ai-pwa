import tempfile
import unittest
from pathlib import Path

from fastapi import HTTPException

from server.avatars import AvatarStore


PNG = b"\x89PNG\r\n\x1a\n" + b"avatar"
JPEG = b"\xff\xd8\xff" + b"avatar"


class AvatarStoreTest(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        self.store = AvatarStore(Path(self.temporary_directory.name) / "avatars", max_bytes=64)

    def tearDown(self):
        self.temporary_directory.cleanup()

    def test_each_owner_has_an_independent_collection_and_current_avatar(self):
        sienna = self.store.add("sienna", PNG)
        lucien = self.store.add("lucien", JPEG)

        self.assertEqual(len(lucien["sienna"]["items"]), 1)
        self.assertEqual(len(lucien["lucien"]["items"]), 1)
        self.assertEqual(sienna["sienna"]["current_id"], sienna["sienna"]["items"][0]["id"])
        self.assertEqual(lucien["lucien"]["current_id"], lucien["lucien"]["items"][0]["id"])

    def test_select_delete_and_reload_keep_collection_consistent(self):
        first = self.store.add("sienna", PNG)["sienna"]["current_id"]
        second = self.store.add("sienna", JPEG)["sienna"]["current_id"]
        selected = self.store.set_current("sienna", first)
        self.assertEqual(selected["sienna"]["current_id"], first)

        remaining = self.store.delete("sienna", first)
        self.assertEqual(remaining["sienna"]["current_id"], second)
        self.assertEqual(AvatarStore(self.store.root).list(), remaining)
        with self.assertRaises(HTTPException):
            self.store.read(first)

    def test_rejects_non_images_and_oversized_images(self):
        with self.assertRaisesRegex(HTTPException, "PNG, JPEG or WebP"):
            self.store.add("sienna", b"not-an-image")
        with self.assertRaisesRegex(HTTPException, "too large"):
            self.store.add("lucien", PNG + b"x" * 100)


if __name__ == "__main__":
    unittest.main()
