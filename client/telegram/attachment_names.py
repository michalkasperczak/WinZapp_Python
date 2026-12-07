"""Select a usable Windows filename for a downloaded Telegram attachment."""

import mimetypes
import ntpath
import re


_EXTENSION = re.compile(r"\.[A-Za-z0-9][A-Za-z0-9_+-]{0,19}$")
_INVALID_NAME = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_GENERIC_MIME = frozenset(("application/octet-stream", "application/unknown"))
_TYPICAL_EXTENSION = {"messagePhoto": ".jpg", "messageVideoNote": ".mp4"}


def _extension(name):
    suffix = ntpath.splitext(name)[1]
    return suffix if _EXTENSION.fullmatch(suffix) else ""


def attachment_filename(message, downloaded, fallback):
    name = _INVALID_NAME.sub("_", ntpath.basename(message.media_name)).strip().rstrip(". ")
    suffix = _extension(name)
    if not suffix:
        content_type = message.mime_type.partition(";")[0].strip().lower()
        inferred = (mimetypes.guess_extension(content_type, strict=False)
                    if content_type and content_type not in _GENERIC_MIME else "")
        inferred = inferred if inferred and _EXTENSION.fullmatch(inferred) else ""
        cached = _extension(ntpath.basename(downloaded))
        suffix = cached if cached.lower() not in ("", ".bin", ".tmp") else (
            inferred or _TYPICAL_EXTENSION.get(message.kind, ""))
        name = (name or fallback) + suffix
    if ntpath.isreserved(name):
        name = "_" + name
    return name


def attachment_wildcard(filename, all_files):
    suffix = _extension(filename)
    all_files_filter = f"{all_files} (*.*)|*.*"
    if suffix:
        return f"{suffix[1:].upper()} (*{suffix})|*{suffix}|{all_files_filter}"
    return all_files_filter
