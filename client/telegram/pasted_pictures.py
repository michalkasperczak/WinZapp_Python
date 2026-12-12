"""Pictures pasted into a Telegram chat: files of ours in the temporary
folder, removed as soon as they are of no more use."""

from __future__ import annotations

from contextlib import suppress
import os
import tempfile
from time import time

import wx

PREFIX = "winzapp-paste-"
# A message waiting for a connection, or failed, can go out much later and needs
# its file for that.
_KEPT_SECONDS = 30 * 24 * 60 * 60


def save_picture(bitmap) -> str:
    """The path of the file the picture is saved in, or "" when it cannot be."""
    try:
        handle, path = tempfile.mkstemp(prefix=PREFIX, suffix=".png")
        os.close(handle)
    except OSError:
        return ""
    if bitmap.SaveFile(path, wx.BITMAP_TYPE_PNG):
        return path
    discard(path)
    return ""


def is_pasted(path) -> bool:
    folder, name = os.path.split(path)
    return name.startswith(PREFIX) and folder == tempfile.gettempdir()


def discard(path) -> None:
    if is_pasted(path):
        with suppress(OSError):
            os.remove(path)


def discard_old() -> None:
    with suppress(OSError), os.scandir(tempfile.gettempdir()) as entries:
        for entry in entries:
            if entry.name.startswith(PREFIX) and time() - entry.stat().st_mtime > _KEPT_SECONDS:
                discard(entry.path)
