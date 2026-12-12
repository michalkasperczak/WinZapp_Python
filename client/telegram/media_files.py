"""What a chosen file goes out to Telegram as: a photo, a video, an animation, music or a plain file."""

from __future__ import annotations

import os
from typing import NamedTuple

DOCUMENT = "messageDocument"

# Telegram's own limits for a photo; a larger picture goes as a file.
PHOTO_FORMATS = frozenset(("JPEG", "MPO", "PNG", "WEBP"))  # MPO: a camera's JPEG of several pictures.
MAX_PHOTO_BYTES = 10 * 1024 * 1024
MAX_PHOTO_SIDES = 10000
MAX_PHOTO_RATIO = 20
# The containers Telegram's apps play; any other video goes as a file.
VIDEO_SUFFIXES = (".mp4", ".m4v", ".mov")


class OutgoingFile(NamedTuple):
    path: str
    kind: str = DOCUMENT
    details: dict = {}  # The fields of TDLib's inputPhoto, inputVideo... known from the file itself.

    @property
    def name(self) -> str:
        return os.path.basename(self.path) or self.path


def max_megabytes(service) -> int:
    options = getattr(service, "options", None)
    return 4000 if isinstance(options, dict) and options.get("is_premium") is True else 2000


def file_size(path) -> int | None:
    """None for a folder, and for a file that is there no more."""
    try:
        return os.path.getsize(path) if os.path.isfile(path) else None
    except OSError:
        return None


def outgoing_file(path: str, media_type: str) -> OutgoingFile:
    """*media_type*: "image", "video", "audio" or "document", as the attach
    menu and the clipboard name it. What cannot be read as such is a document."""
    reader = {"image": _picture, "video": _video, "audio": _audio}.get(media_type)
    try:
        kind, details = reader(path) if reader else (DOCUMENT, {})
    except Exception:  # noqa: BLE001 - a damaged file still goes as a file
        kind, details = DOCUMENT, {}
    return OutgoingFile(path, kind, details)


def _picture(path):
    from PIL import Image

    with Image.open(path) as image:
        picture, (width, height) = image.format, image.size
    size = {"width": width, "height": height}
    if picture == "GIF":
        return "messageAnimation", size
    if (picture not in PHOTO_FORMATS or os.path.getsize(path) > MAX_PHOTO_BYTES
            or width + height > MAX_PHOTO_SIDES or max(width, height) > MAX_PHOTO_RATIO * min(width, height)):
        return DOCUMENT, {}
    return "messagePhoto", size


def _seconds(container):
    return max(0, round(container.duration / 1_000_000)) if container.duration else 0


def _video(path):
    if not path.lower().endswith(VIDEO_SUFFIXES):
        return DOCUMENT, {}
    import av

    with av.open(path) as container:
        stream = container.streams.video[0]
        width, height = stream.width, stream.height
        # A phone held upright writes the film lying down, with a note to turn it.
        if getattr(next(container.decode(stream), None), "rotation", 0) % 180 == 90:
            width, height = height, width
        return "messageVideo", {"duration": _seconds(container), "width": width, "height": height,
                                "supports_streaming": True}


def _audio(path):
    import av

    with av.open(path) as container:
        # Ogg keeps the tags with the stream, the other formats with the file.
        tags = {name.casefold(): value for source in (container.streams.audio[0], container)
                for name, value in source.metadata.items()}
        return "messageAudio", {"duration": _seconds(container), "title": tags.get("title", ""),
                                "performer": tags.get("artist", "")}
