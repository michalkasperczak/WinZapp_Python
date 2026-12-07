"""Native keyboard selection for Telegram chats and contacts."""

from __future__ import annotations

from dataclasses import dataclass

import wx

from ui.accessible import AccessibleMessagesListControl
from ui.conversation_panel.forwarding import focus_first_result


@dataclass(frozen=True, slots=True)
class Choice:
    value: object
    label: str


def filter_choices(choices, query):
    words = query.casefold().split()
    return [choice for choice in choices if all(word in choice.label.casefold() for word in words)]


class TelegramChoiceDialog(wx.Dialog):
    def __init__(self, parent, title, list_label, choices, *, multiple=False, results_first=False,
                 selected_value=None):
        super().__init__(parent, title=title, style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.choices = choices
        self.multiple = multiple
        self.checked = set()
        i18n = parent.i18n
        search_label = i18n.t("forward_search_label")
        self.search = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER, name=search_label.replace("&", ""))
        list_type = wx.CheckListBox if multiple else wx.ListBox
        self.results = list_type(self, name=list_label, size=(480, 260))
        self.results.SetAccessible(AccessibleMessagesListControl(list_label))
        self.ok = wx.Button(self, wx.ID_OK, i18n.t("ok"))
        self.ok.SetDefault()
        cancel = wx.Button(self, wx.ID_CANCEL, i18n.t("cancel"))
        buttons = wx.StdDialogButtonSizer()
        buttons.AddButton(self.ok)
        buttons.AddButton(cancel)
        buttons.Realize()
        layout = wx.BoxSizer(wx.VERTICAL)
        self._layout_picker_fields(layout, search_label, list_label, results_first)
        layout.Add(buttons, 0, wx.ALIGN_RIGHT | wx.ALL, 6)
        self.SetSizerAndFit(layout)
        self.SetMinSize(self.GetSize())
        self.search.Bind(wx.EVT_TEXT, self._refill)
        self.search.Bind(wx.EVT_TEXT_ENTER, self._focus_results)
        self.search.Bind(wx.EVT_KEY_DOWN, self._search_key)
        self.results.Bind(wx.EVT_LISTBOX, self._refresh_ok)
        if multiple:
            self.results.Bind(wx.EVT_CHECKLISTBOX, self._on_check)
        else:
            self.results.Bind(wx.EVT_LISTBOX_DCLICK, self._accept)
        if results_first and not multiple:
            self.results.Bind(wx.EVT_KEY_DOWN, self._result_key)
        self.ok.Bind(wx.EVT_BUTTON, self._accept)
        self._visible = []
        self._refill(selected_value=selected_value)
        self._focus_initial_control(results_first)

    def _layout_picker_fields(self, layout, search_label, list_label, results_first):
        search = (wx.StaticText(self, label=search_label), self.search)
        results = (wx.StaticText(self, label=list_label), self.results)
        if results_first:
            self.search.MoveAfterInTabOrder(self.results)
        controls = (*results, *search) if results_first else (*search, *results)
        for control in controls:
            layout.Add(control, 1 if control is self.results else 0, wx.EXPAND | wx.ALL, 6)

    def _focus_initial_control(self, results_first):
        control = self.results if results_first and self._visible else self.search
        control.SetFocus()

    def _focus_visible_results(self):
        if not self.IsBeingDeleted() and self.IsShownOnScreen():
            self._focus_initial_control(True)

    def selected_values(self):
        if self.multiple:
            return [choice.value for choice in self.choices if choice.value in self.checked]
        index = self.results.GetSelection()
        return [self._visible[index].value] if 0 <= index < len(self._visible) else []

    def _accept(self, event):
        if self.selected_values():
            self.EndModal(wx.ID_OK)

    def _result_key(self, event):
        if event.GetKeyCode() in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not event.GetModifiers():
            self._accept(event)
        else:
            event.Skip()

    def _search_key(self, event):
        if not focus_first_result(event, self.results):
            event.Skip()

    def _focus_results(self, event):
        if self._visible:
            self.results.SetFocus()

    def _refresh_ok(self, event=None):
        self.ok.Enable(bool(self.selected_values()))

    def _on_check(self, event):
        index = event.GetInt()
        value = self._visible[index].value
        if self.results.IsChecked(index):
            self.checked.add(value)
        else:
            self.checked.discard(value)
        self._refresh_ok()

    def _refill(self, event=None, *, selected_value=None):
        previous = self.results.GetSelection()
        if 0 <= previous < len(self._visible):
            selected_value = self._visible[previous].value
        self._visible = filter_choices(self.choices, self.search.GetValue())
        self.results.Set([choice.label for choice in self._visible])
        if self.multiple:
            for index, choice in enumerate(self._visible):
                self.results.Check(index, choice.value in self.checked)
        if self._visible:
            index = next((i for i, choice in enumerate(self._visible)
                          if selected_value is not None and choice.value == selected_value), 0)
            self.results.SetSelection(index)
        self._refresh_ok()


def choose(parent, title, label, choices, *, multiple=False, results_first=False, selected_value=None):
    previous = wx.Window.FindFocus()
    with TelegramChoiceDialog(parent, title, label, choices, multiple=multiple, results_first=results_first,
                              selected_value=selected_value) as dialog:
        if results_first:
            wx.CallAfter(dialog._focus_visible_results)
        values = dialog.selected_values() if dialog.ShowModal() == wx.ID_OK else []
    restore_focus(previous)
    return values


def restore_focus(control):
    if control and not control.IsBeingDeleted() and control.IsShownOnScreen() and not control.HasFocus():
        control.SetFocus()


def show_profile_text(parent, title, lines):
    previous = wx.Window.FindFocus()
    with wx.Dialog(parent, title=title, style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER) as dialog:
        details = wx.TextCtrl(dialog, value="\n".join(lines), size=(550, 310), name=title,
                              style=wx.TE_READONLY | wx.TE_MULTILINE)
        layout = wx.BoxSizer(wx.VERTICAL)
        layout.Add(details, 1, wx.EXPAND | wx.ALL, 8)
        close = wx.Button(dialog, wx.ID_CLOSE, parent.i18n.t("close"))
        close.Bind(wx.EVT_BUTTON, lambda event: dialog.EndModal(wx.ID_CLOSE))
        dialog.SetEscapeId(wx.ID_CLOSE)
        layout.Add(close, 0, wx.ALIGN_RIGHT | wx.ALL, 8)
        dialog.SetSizerAndFit(layout)
        details.SetInsertionPoint(0)
        details.SetFocus()
        dialog.ShowModal()
    restore_focus(previous)
