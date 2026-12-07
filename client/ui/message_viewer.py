"""Shared full-text viewer for WinZapp messages."""

import wx
import pyperclip

from core.wrapped_text import (
    original_range,
    selection_offsets,
    message_viewer_wraps,
    switch_wrap,
    viewer_text,
)


def show_message_text(window, text, *, title=None, allow_copy=True):
    i18n = window.i18n

    # Use wx.Frame with parent=None so the window is completely independent:
    # it appears in the taskbar, stays visible when Alt+Tab switches away from
    # WinZapp, and never blocks the main window's input focus.
    dlg = wx.Frame(
        None,
        title=title or i18n.t("msg_text_title"),
        style=wx.DEFAULT_FRAME_STYLE | wx.FRAME_NO_TASKBAR,
        size=(480, 320),
    )
    panel = wx.Panel(dlg)
    sizer = wx.BoxSizer(wx.VERTICAL)
    text_ctrl = wx.TextCtrl(
        panel, value=viewer_text(text, message_viewer_wraps(window.settings)),
        style=wx.TE_MULTILINE | wx.TE_READONLY | wx.TE_DONTWRAP, name=title or i18n.t("msg_text_title"),
    )
    sizer.Add(text_ctrl, 1, wx.EXPAND | wx.ALL, 8)
    # The wrap above (unless the box below is off, #923) is only for
    # line-by-line reading. Copying hands out
    # the message as written: the same range of the original, with its
    # spaces where the wrap put breaks. Ctrl+C / Ctrl+Insert are consumed
    # here; the native context menu's Copy arrives as EVT_TEXT_COPY.
    # Neither handler calls Skip(), and that is what keeps the native
    # control from copying the wrapped text on top of ours.
    def _copy_original(event=None):
        if not allow_copy:
            return
        offsets = selection_offsets(
            text_ctrl.GetRange, text_ctrl.GetStringSelection,
            *text_ctrl.GetSelection(),
        )
        if not offsets:
            return
        copied = original_range(text, *offsets)
        if not copied:
            return
        # pyperclip, like the other text copies: wx.TheClipboard without
        # Flush() loses the text when WinZapp exits.
        try:
            pyperclip.copy(copied)
        except Exception:
            window.output(i18n.t("msg_copy_error"))

    def _on_text_key(event):
        key = event.GetKeyCode()
        if event.GetModifiers() == wx.MOD_CONTROL and key in (ord("C"), wx.WXK_INSERT):
            _copy_original()
            return
        event.Skip()

    text_ctrl.Bind(wx.EVT_KEY_DOWN, _on_text_key)
    text_ctrl.Bind(wx.EVT_TEXT_COPY, _copy_original)

    # "Wrap long lines" (issue #923): off shows only the message's own
    # line breaks. Both views have the original's length, so the reading
    # position and the copy above survive the switch.
    settings = window.settings
    wrap_check = wx.CheckBox(panel, label=i18n.t("msg_text_word_wrap"))
    wrap_check.SetValue(message_viewer_wraps(settings))

    def _on_wrap(event):
        point = len(text_ctrl.GetRange(0, text_ctrl.GetInsertionPoint()))
        shown, native = switch_wrap(settings, text, wrap_check.GetValue(), point)
        window._schedule_save_settings()
        text_ctrl.ChangeValue(shown)
        text_ctrl.SetInsertionPoint(native)

    wrap_check.Bind(wx.EVT_CHECKBOX, _on_wrap)
    sizer.Add(wrap_check, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
    close_btn = wx.Button(panel, wx.ID_CANCEL, label=i18n.t("close"))
    sizer.Add(close_btn, 0, wx.ALIGN_RIGHT | wx.RIGHT | wx.BOTTOM, 8)
    panel.SetSizer(sizer)
    dlg_sizer = wx.BoxSizer(wx.VERTICAL)
    dlg_sizer.Add(panel, 1, wx.EXPAND)
    dlg.SetSizer(dlg_sizer)
    close_btn.Bind(wx.EVT_BUTTON, lambda e: dlg.Destroy())
    dlg.Bind(wx.EVT_CLOSE, lambda e: dlg.Destroy())
    dlg.Bind(
        wx.EVT_CHAR_HOOK,
        lambda e: dlg.Destroy() if e.GetKeyCode() == wx.WXK_ESCAPE else e.Skip(),
    )
    text_ctrl.SetFocus()
    dlg.CentreOnScreen()
    dlg.Show()
