import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from server.image_input import prepare_image


class ImageInputTest(unittest.TestCase):
    def test_large_image_is_reduced_without_changing_original(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "original.png"
            Image.new("RGB", (4200, 4200), "red").save(path)
            original = path.read_bytes()
            data, mime = prepare_image(path, "image/png")
            with Image.open(io.BytesIO(data)) as image:
                self.assertEqual(image.size, (2100, 2100))
                self.assertEqual(image.format, "JPEG")
            self.assertEqual(mime, "image/jpeg")
            self.assertEqual(path.read_bytes(), original)

    def test_model_edge_limit_preserves_aspect_ratio(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "original.png"
            Image.new("RGB", (2400, 1800), "red").save(path)
            data, _ = prepare_image(path, "image/png", max_edge=2048)
            with Image.open(io.BytesIO(data)) as image:
                self.assertEqual(image.size, (2048, 1536))

    def test_gif_is_passed_through(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "animation.gif"
            Image.new("RGB", (2, 2), "red").save(path)
            data, mime = prepare_image(path, "image/gif")
            self.assertEqual(data, path.read_bytes())
            self.assertEqual(mime, "image/gif")
