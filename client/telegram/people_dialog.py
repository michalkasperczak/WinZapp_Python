"""The windows that list people: a Telegram group's or channel's, and those blocked.

They only show rows and pass on keys; what they mean is PeopleBrowser's
(panel_group_members.py) and BlockedPeople's (panel_blocked_people.py),
which are tested without a window.
"""

from __future__ import annotations

import wx

from ui.dialogs.labelled_control import add_labelled

#: A pause in typing before the server is asked, so a word is one search.
SEARCH_DELAY_MS = 400
_FORWARD_KEYS = (wx.WXK_DOWN, wx.WXK_PAGEDOWN, wx.WXK_END)


class PeopleRows:
    """The rows of a window with a *list* box and a *status* text."""

    def selected_index(self):
        return self.list.GetSelection()

    def show_rows(self, rows, placeholder, selected=0):
        """All the rows anew; with none, one row that says *placeholder*."""
        self.list.Freeze()
        try:
            self.list.Set(rows or [placeholder])
            self.list.SetSelection(selected if rows else 0)
        finally:
            self.list.Thaw()

    def append_rows(self, rows):
        """More rows below, with the selection where it is."""
        self.list.Freeze()
        try:
            self.list.AppendItems(rows)
        finally:
            self.list.Thaw()

    def remove_row(self, index, placeholder):
        selected = self.list.GetSelection()
        self.list.Freeze()
        try:
            self.list.Delete(index)
            if not self.list.GetCount():
                self.list.Append(placeholder)
            if selected > index:
                selected -= 1
            self.list.SetSelection(max(0, min(selected, self.list.GetCount() - 1)))
        finally:
            self.list.Thaw()

    def show_status(self, text):
        self.status.SetLabel(text)
        self.status.Wrap(max(200, self.GetClientSize().width - 16))
        self.Layout()


class TelegramPeopleDialog(PeopleRows, wx.Dialog):
    def __init__(self, parent, browser, title):
        super().__init__(parent, title=title, style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.browser = browser
        self.i18n = i18n = parent.i18n
        self._search_call = None
        sizer = wx.BoxSizer(wx.VERTICAL)
        self.list = add_labelled(self, sizer, i18n.t("channel_people_list"),
                                 lambda: wx.ListBox(self, size=(520, 300), style=wx.LB_SINGLE), 1)
        self.search = add_labelled(self, sizer, i18n.t("telegram_people_search"),
                                   lambda: wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER))
        self.status = wx.StaticText(self)
        sizer.Add(self.status, 0, wx.EXPAND | wx.ALL, 8)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.write = wx.Button(self, wx.ID_ANY, i18n.t("telegram_people_write"))
        close = wx.Button(self, wx.ID_CANCEL, i18n.t("close"))
        for button in (self.write, close):
            buttons.Add(button, 0, wx.ALL, 4)
        sizer.Add(buttons, 0, wx.ALIGN_RIGHT | wx.ALL, 4)
        self.SetSizerAndFit(sizer)
        self.SetMinSize(self.GetSize())
        self.list.Bind(wx.EVT_LISTBOX, self._on_selected)
        self.list.Bind(wx.EVT_LISTBOX_DCLICK, lambda event: browser.run_main())
        self.list.Bind(wx.EVT_CONTEXT_MENU, self._on_context_menu)
        self.search.Bind(wx.EVT_TEXT, self._on_search_text)
        self.write.Bind(wx.EVT_BUTTON, lambda event: browser.write())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        # An empty list says nothing: until the people arrive, a row says why.
        self.show_rows([], i18n.t("loading"))
        self.list.SetFocus()
        self.CentreOnParent()

    # For PeopleBrowser

    def enable_write(self, enabled):
        if self.write.HasFocus() and not enabled:
            self.list.SetFocus()
        self.write.Enable(enabled)

    def popup(self, entries):
        """The chosen name out of (name, label) *entries*, or ""."""
        chosen = []
        menu = wx.Menu()
        try:
            for name, label in entries:
                item = menu.Append(wx.ID_ANY, label)
                menu.Bind(wx.EVT_MENU, lambda event, name=name: chosen.append(name), item)
            self.list.PopupMenu(menu)
        finally:
            menu.Destroy()
        return chosen[0] if chosen else ""

    def confirm(self, question, title):
        return wx.MessageBox(question, title, wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self) == wx.YES

    def finish(self):
        """Close the window from a command."""
        self.stop_search()
        if self.IsModal():
            self.EndModal(wx.ID_OK)

    def stop_search(self):
        call, self._search_call = self._search_call, None
        if call is not None:
            call.Stop()

    # Keys

    def _on_key(self, event):
        key, focus = event.GetKeyCode(), self.FindFocus()
        if not event.HasAnyModifiers():
            if key in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and focus is self.list:
                self.browser.run_main()
                return
            if focus is self.search and key in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER, wx.WXK_DOWN):
                self._search_now()
                self.list.SetFocus()
                return
            if focus is self.list and key in _FORWARD_KEYS and self.list.GetSelection() >= self.list.GetCount() - 1:
                self.browser.load_more()
        event.Skip()

    def _on_selected(self, event):
        self.browser.selection_changed()

    def _on_context_menu(self, event):
        position = event.GetPosition()
        if position != wx.DefaultPosition:
            index = self.list.HitTest(self.list.ScreenToClient(position))
            if index < 0:
                return
            self.list.SetSelection(index)
            self.browser.selection_changed()
        self.browser.show_menu()

    def _on_search_text(self, event):
        self.stop_search()
        self._search_call = wx.CallLater(SEARCH_DELAY_MS, self._search_now)

    def _search_now(self):
        self.stop_search()
        self.browser.search(self.search.GetValue())


class BlockedPeopleDialog(PeopleRows, wx.Dialog):
    def __init__(self, parent, browser):
        self.i18n = i18n = parent.i18n
        super().__init__(parent, title=i18n.t("telegram_blocked_people"),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.browser = browser
        sizer = wx.BoxSizer(wx.VERTICAL)
        self.list = add_labelled(self, sizer, i18n.t("channel_people_list"),
                                 lambda: wx.ListBox(self, size=(520, 300), style=wx.LB_SINGLE), 1)
        self.status = wx.StaticText(self)
        sizer.Add(self.status, 0, wx.EXPAND | wx.ALL, 8)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        self.unblock = wx.Button(self, label=i18n.t("unblock_contact"))
        self.open_chat = wx.Button(self, label=i18n.t("telegram_open_chat"))
        close = wx.Button(self, wx.ID_CANCEL, i18n.t("close"))
        for button in (self.unblock, self.open_chat, close):
            buttons.Add(button, 0, wx.ALL, 4)
        sizer.Add(buttons, 0, wx.ALIGN_RIGHT | wx.ALL, 4)
        self.SetSizerAndFit(sizer)
        self.SetMinSize(self.GetSize())
        self.list.Bind(wx.EVT_LISTBOX, lambda event: browser.selection_changed())
        self.list.Bind(wx.EVT_LISTBOX_DCLICK, lambda event: browser.show_person())
        self.unblock.Bind(wx.EVT_BUTTON, lambda event: browser.unblock())
        self.open_chat.Bind(wx.EVT_BUTTON, lambda event: browser.open_chat())
        self.Bind(wx.EVT_CHAR_HOOK, self._on_key)
        self.show_rows([], i18n.t("loading"))
        self.enable_commands(False)
        self.list.SetFocus()
        self.CentreOnParent()

    def enable_commands(self, enabled):
        for button in (self.unblock, self.open_chat):
            if button.HasFocus() and not enabled:
                self.list.SetFocus()
            button.Enable(enabled)

    def finish(self):
        """Close the window from a command."""
        if self.IsModal():
            self.EndModal(wx.ID_OK)

    def _on_key(self, event):
        key = event.GetKeyCode()
        if not event.HasAnyModifiers() and self.FindFocus() is self.list:
            if key in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
                self.browser.show_person()
                return
            if key in (wx.WXK_DELETE, wx.WXK_NUMPAD_DELETE):
                self.browser.unblock()
                return
            if key in _FORWARD_KEYS and self.list.GetSelection() >= self.list.GetCount() - 1:
                self.browser.load_more()
        event.Skip()
