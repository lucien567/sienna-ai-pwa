"""Prepare model input without changing the uploaded original."""

from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps


def prepare_image(path: str | Path, mime: str) -> tuple[bytes, str]:
    path = Path(path)
    if mime == "image/gif":
        return path.read_bytes(), mime
    with Image.open(path) as source:
        width, height = source.size
        rotated = source.getexif().get(274) in (5, 6, 7, 8)
        factor = 1
        while max(width // factor, height // factor) > 10000 or (width // factor) * (height // factor) > 16_000_000:
            factor *= 2
        source.draft("RGB", (max(1, width // factor), max(1, height // factor)))
        image = ImageOps.exif_transpose(source)
        target = (max(1, width // factor), max(1, height // factor))
        image.thumbnail(target[::-1] if rotated else target)
        if image.mode != "RGB":
            image = image.convert("RGB")
        output = BytesIO()
        image.save(output, format="JPEG", quality=85)
        return output.getvalue(), "image/jpeg"
