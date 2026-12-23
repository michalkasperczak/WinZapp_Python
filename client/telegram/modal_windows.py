"""The modal windows open over the Telegram panel, one on top of another.

Only the topmost one can be ended: ending a window underneath hides it and
leaves it running. When the account is closed they are therefore ended from
the top down, each once the one over it is gone.
"""

from __future__ import annotations

from contextlib import contextmanager

import wx

#: How long to wait for a window that is not one of these to go away.
_RETRY_MS = 300

_windows = []   # the topmost last; None stands for a native menu or message box
_ending = False


@contextmanager
def _open(window):
    global _ending
    _windows.append(window)
    try:
        yield
    finally:
        _windows.pop()
        if not _windows:
            _ending = False
        elif _ending:
            _end_top()


def show_modal(dialog, show=None):
    """dialog.ShowModal() (or *show()*, a class's own), counted among the
    open windows."""
    if _ending:
        return wx.ID_CANCEL
    with _open(dialog):
        return (show or dialog.ShowModal)()


def native_window():
    """A context for showing a menu or message box, which only the user closes."""
    return _open(None)


def any_open():
    return bool(_windows)


def is_open(dialog):
    return not _ending and dialog in _windows


def is_on_top(dialog):
    return is_open(dialog) and _windows[-1] is dialog


def end_windows():
    """Close all of them, now or as soon as the ones on top have gone."""
    global _ending
    if _windows:
        _ending = True
        _end_top()


def _end_top():
    dialog = _windows[-1] if _windows else None
    if not _ending or dialog is None or not dialog.IsModal():
        return
    if dialog.IsEnabled():
        dialog.EndModal(wx.ID_CANCEL)
    else:
        # Under a modal window that is none of these.
        wx.CallLater(_RETRY_MS, _end_top)
