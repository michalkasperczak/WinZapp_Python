"""Plain text paste from list controls."""

import wx

from core.utils import to_editor_line_endings


def read_clipboard_text():
    clipboard = wx.TheClipboard
    if not clipboard.Open():
        return ""
    try:
        # An Explorer selection or bitmap may also advertise a text format.
        # Those representations belong to the editor's attachment handler.
        if any(clipboard.IsSupported(wx.DataFormat(kind)) for kind in (wx.DF_FILENAME, wx.DF_BITMAP)):
            return ""
        if not clipboard.IsSupported(wx.DataFormat(wx.DF_UNICODETEXT)):
            return ""
        data = wx.TextDataObject()
        return to_editor_line_endings(data.GetText()) if clipboard.GetData(data) else ""
    finally:
        clipboard.Close()
