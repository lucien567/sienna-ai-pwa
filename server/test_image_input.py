import io
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from server.image_input import prepare_image, prepare_image_bytes, prepare_chat_image_bytes, CHAT_IMAGE_MAX_BYTES


class ImageInputTest(unittest.TestCase):
    def test_chat_resize_orientation_and_small_images_are_not_upscaled(self):
        for size, orientation, expected in [((1200, 2670), None, (460, 1024)),
                                             ((1600, 800), 6, (512, 1024)),
                                             ((120, 60), None, (120, 60))]:
            with self.subTest(size=size, orientation=orientation):
                image = Image.new("RGB", size, "red")
                image.paste("blue", (0, size[1] // 2, size[0], size[1]))
                original = io.BytesIO()
                exif = Image.Exif()
                if orientation:
                    exif[274] = orientation
                image.save(original, format="JPEG", exif=exif)
                data, mime = prepare_chat_image_bytes(original.getvalue(), "image/jpeg")
                self.assertEqual(mime, "image/jpeg")
                with Image.open(io.BytesIO(data)) as result:
                    self.assertEqual(result.size, expected)
                    self.assertIsNone(result.getexif().get(274))
                    # Both halves survive: resizing must not crop the image.
                    self.assertNotEqual(result.getpixel((5, 5)), result.getpixel((expected[0]-6, expected[1]-6)))

    def test_chat_encoding_has_byte_budget_and_is_reused_without_generation_loss(self):
        noise = Image.effect_noise((1800, 1400), 100).convert("RGB")
        source = io.BytesIO()
        noise.save(source, format="PNG")
        data, mime = prepare_chat_image_bytes(source.getvalue(), "image/png")
        self.assertLessEqual(len(data), CHAT_IMAGE_MAX_BYTES)
        with Image.open(io.BytesIO(data)) as result:
            self.assertLessEqual(max(result.size), 1024)
        self.assertEqual(prepare_chat_image_bytes(data, mime), (data, mime))
        self.assertEqual(prepare_image_bytes(data, mime), (data, mime))
        self.assertEqual(prepare_image_bytes(data, mime, siwc=True), (data, mime))

    def test_siwc_history_copy_is_deterministic_and_leaves_source_untouched(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "history.png"
            Image.new("RGB", (1200, 2670), "red").save(path)
            original = path.read_bytes()
            first = prepare_image(path, "image/png", siwc=True)
            self.assertEqual(first, prepare_image(path, "image/png", siwc=True))
            self.assertEqual(path.read_bytes(), original)
            with Image.open(io.BytesIO(first[0])) as result:
                self.assertEqual(result.size, (460, 1024))
            with Image.open(io.BytesIO(prepare_image(path, "image/png")[0])) as result:
                self.assertEqual(result.size, (1200, 2670))

    def test_chat_animation_retains_frames_timing_and_loop(self):
        original = io.BytesIO()
        Image.new("RGB", (1400, 700), "red").save(original, format="GIF", save_all=True,
            append_images=[Image.new("RGB", (1400, 700), "blue")], duration=[100, 200], loop=2)
        data, mime = prepare_chat_image_bytes(original.getvalue(), "image/gif")
        self.assertEqual(mime, "image/gif")
        with Image.open(io.BytesIO(data)) as result:
            self.assertEqual(result.size, (1024, 512))
            self.assertEqual(result.n_frames, 2)
            self.assertEqual(result.info["loop"], 2)
            self.assertEqual(result.info["duration"], 100)
            result.seek(1)
            self.assertEqual(result.info["duration"], 200)
        self.assertEqual(prepare_image_bytes(data, mime, siwc=True), (data, mime))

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

    def test_gif_is_passed_through(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "animation.gif"
            Image.new("RGB", (2, 2), "red").save(path)
            data, mime = prepare_image(path, "image/gif")
            self.assertEqual(data, path.read_bytes())
            self.assertEqual(mime, "image/gif")
