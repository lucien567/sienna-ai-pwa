"""Prepare model input without changing the uploaded original."""

from io import BytesIO
from pathlib import Path

from PIL import Image, ImageOps, ImageSequence

CHAT_IMAGE_MAX_EDGE = 1024
# Local encoding budget, not a claim about the upstream API's size limit.
CHAT_IMAGE_MAX_BYTES = 192 * 1024
_CHAT_IMAGE_MARKER = b"sienna-chat-image-v1"


def prepare_image(path: str | Path, mime: str, *, siwc: bool = False) -> tuple[bytes, str]:
    path = Path(path)
    return prepare_image_bytes(path.read_bytes(), mime, siwc=siwc)


def prepare_image_bytes(data: bytes, mime: str, *, siwc: bool = False) -> tuple[bytes, str]:
    if mime == "image/gif" and not siwc:
        return data, mime
    with Image.open(BytesIO(data)) as source:
        bounded = max(source.size) <= CHAT_IMAGE_MAX_EDGE
        prepared = source.info.get("comment") == _CHAT_IMAGE_MARKER
        if bounded and prepared:
            return data, Image.MIME[source.format]
        if siwc:
            if bounded and len(data) <= CHAT_IMAGE_MAX_BYTES:
                return data, mime
            return prepare_chat_image_bytes(data, mime)
    return _prepare_image(BytesIO(data))


def prepare_chat_image_bytes(data: bytes, mime: str) -> tuple[bytes, str]:
    """Encode once from source pixels; never resize or re-encode a saved derivative."""
    with Image.open(BytesIO(data)) as source:
        if max(source.size) <= CHAT_IMAGE_MAX_EDGE and source.info.get("comment") == _CHAT_IMAGE_MARKER:
            return data, Image.MIME[source.format]
        animated = bool(getattr(source, "is_animated", False))
        if animated:
            frames = [frame.convert("RGBA") for frame in ImageSequence.Iterator(source)]
            durations = [frame.info.get("duration", 100) for frame in ImageSequence.Iterator(source)]
            loop = source.info.get("loop")
        else:
            image = ImageOps.exif_transpose(source)
            if image.mode in ("RGBA", "LA") or "transparency" in image.info:
                background = Image.new("RGB", image.size, "white")
                rgba = image.convert("RGBA")
                background.paste(rgba, mask=rgba.getchannel("A"))
                image = background
            frames = [image.convert("RGB")]
        edge = min(CHAT_IMAGE_MAX_EDGE, max(frames[0].size))
        while True:
            resized = []
            for frame in frames:
                current = frame.copy()
                current.thumbnail((edge, edge), Image.Resampling.LANCZOS)
                resized.append(current)
            output = BytesIO()
            if animated:
                options = {"loop": loop} if loop is not None else {}
                resized[0].save(output, format="GIF", save_all=True, append_images=resized[1:],
                    duration=durations, disposal=2, comment=_CHAT_IMAGE_MARKER, **options)
                result_mime = "image/gif"
            else:
                resized[0].save(output, format="JPEG", quality=85, optimize=True, comment=_CHAT_IMAGE_MARKER)
                result_mime = "image/jpeg"
            encoded = output.getvalue()
            if len(encoded) <= CHAT_IMAGE_MAX_BYTES or edge == 1:
                return encoded, result_mime
            # Every candidate starts from decoded source pixels, avoiding cumulative loss.
            edge = max(1, min(edge - 1, int(edge * (CHAT_IMAGE_MAX_BYTES / len(encoded)) ** .5 * .95)))


def _prepare_image(input_image) -> tuple[bytes, str]:
    with Image.open(input_image) as source:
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
