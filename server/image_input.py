"""Prepare model input without changing the uploaded original."""

from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps


def prepare_image(path: str | Path, mime: str, *, max_edge: int = 10000) -> tuple[bytes, str]:
    path = Path(path)
    if mime == "image/gif":
        return path.read_bytes(), mime
    return _prepare_image(path, max_edge=max_edge)


def prepare_image_bytes(data: bytes, mime: str) -> tuple[bytes, str]:
    if mime == "image/gif":
        return data, mime
    return _prepare_image(BytesIO(data))


def _prepare_image(input_image, *, max_edge: int = 10000) -> tuple[bytes, str]:
    with Image.open(input_image) as source:
        width, height = source.size
        rotated = source.getexif().get(274) in (5, 6, 7, 8)
        factor = 1
        while max(width // factor, height // factor) > 10000 or (width // factor) * (height // factor) > 16_000_000:
            factor *= 2
        source.draft("RGB", (max(1, width // factor), max(1, height // factor)))
        image = ImageOps.exif_transpose(source)
        scale = min(1 / factor, max_edge / max(width, height))
        target = (max(1, int(width * scale)), max(1, int(height * scale)))
        image.thumbnail(target[::-1] if rotated else target)
        if image.mode != "RGB":
            image = image.convert("RGB")
        output = BytesIO()
        image.save(output, format="JPEG", quality=85)
        return output.getvalue(), "image/jpeg"
