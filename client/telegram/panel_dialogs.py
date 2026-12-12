"""Native keyboard selection for Telegram chats and contacts."""

from __future__ import annotations

from dataclasses import dataclass

import wx

from ui.accessible import AccessibleMessagesListControl
from ui.conversation_panel.forwarding import focus_first_result

from .modal_windows import native_window, show_modal


@dataclass(frozen=True, slots=True)
class Choice:
    value: object
    label: str


def filter_choices(choices, query):
    words = query.casefold().split()
    return [choice for choice in choices if all(word in choice.label.casefold() for word in words)]


class TelegramChoiceDialog(wx.Dialog):
    def __init__(self, parent, title, list_label, choices, *, multiple=False, results_first=False,
                 selected_value=None, checked=(), commands=()):
        super().__init__(parent, title=title, style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.choices = choices
        self.command = None
        self.multiple = multiple
        self.checked = set(checked) if multiple else set()
        i18n = parent.i18n
        search_label = i18n.t("forward_search_label")
        self.search = wx.TextCtrl(self, style=wx.TE_PROCESS_ENTER, name=search_label.replace("&", ""))
        list_type = wx.CheckListBox if multiple else wx.ListBox
        self.results = list_type(self, name=list_label, size=(480, 260))
        self.results.SetAccessible(AccessibleMessagesListControl(list_label))
        self.command_buttons = [wx.Button(self, label=text) for _, text in commands]
        self.ok = wx.Button(self, wx.ID_OK, i18n.t("ok"))
        self.ok.SetDefault()
        cancel = wx.Button(self, wx.ID_CANCEL, i18n.t("cancel"))
        buttons = wx.StdDialogButtonSizer()
        buttons.AddButton(self.ok)
        buttons.AddButton(cancel)
        buttons.Realize()
        layout = wx.BoxSizer(wx.VERTICAL)
        self._layout_picker_fields(layout, search_label, list_label, results_first)
        for button, (command, _) in zip(self.command_buttons, commands):
            button.Bind(wx.EVT_BUTTON, lambda event, command=command: self._pick_command(command))
            layout.Add(button, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 6)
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
        if self.command is not None:
            return [self.command]
        if self.multiple:
            return [choice.value for choice in self.choices if choice.value in self.checked]
        index = self.results.GetSelection()
        return [self._visible[index].value] if 0 <= index < len(self._visible) else []

    def _accept(self, event):
        if self.selected_values():
            self.EndModal(wx.ID_OK)

    def _pick_command(self, command):
        self.command = command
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


def choose(parent, title, label, choices, *, multiple=False, results_first=False, selected_value=None,
           checked=(), commands=()):
    """The chosen values; with *multiple*, the values in *checked* start checked.
    *commands*, (value, label) pairs, are buttons under the list; pressing one
    gives its value alone."""
    previous = wx.Window.FindFocus()
    with TelegramChoiceDialog(parent, title, label, choices, multiple=multiple, results_first=results_first,
                              selected_value=selected_value, checked=checked, commands=commands) as dialog:
        if results_first:
            wx.CallAfter(dialog._focus_visible_results)
        values = dialog.selected_values() if show_modal(dialog) == wx.ID_OK else []
    restore_focus(previous)
    return values


def confirm(parent, question, title):
    """Yes or No; unlike in wx.MessageBox, Escape is No."""
    t = parent.i18n.t
    dialog = wx.MessageDialog(parent, question, title, wx.OK | wx.CANCEL | wx.CANCEL_DEFAULT | wx.ICON_QUESTION)
    try:
        dialog.SetOKCancelLabels(t("yes_button"), t("no_button"))
        with native_window():
            return dialog.ShowModal() == wx.ID_OK
    finally:
        dialog.Destroy()


def restore_focus(control):
    if control and not control.IsBeingDeleted() and control.IsShownOnScreen() and not control.HasFocus():
        control.SetFocus()


class ProfileTextDialog(wx.Dialog):
    """Lines of read-only text and a Close button."""

    def __init__(self, parent, title, lines):
        super().__init__(parent, title=title, style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self.i18n = parent.i18n
        self.text = wx.TextCtrl(self, value="\n".join(lines), size=(550, 310), name=title,
                                style=wx.TE_READONLY | wx.TE_MULTILINE)
        layout = wx.BoxSizer(wx.VERTICAL)
        layout.Add(self.text, 1, wx.EXPAND | wx.ALL, 8)
        row = wx.BoxSizer(wx.HORIZONTAL)
        for button in self._create_buttons():
            row.Add(button, 0, wx.RIGHT, 8)
        close = wx.Button(self, wx.ID_CLOSE, self.i18n.t("close"))
        close.Bind(wx.EVT_BUTTON, lambda event: self.EndModal(wx.ID_CLOSE))
        self.SetEscapeId(wx.ID_CLOSE)
        row.Add(close)
        layout.Add(row, 0, wx.ALIGN_RIGHT | wx.ALL, 8)
        self.SetSizerAndFit(layout)
        self.text.SetInsertionPoint(0)
        self.text.SetFocus()

    def _create_buttons(self):
        """The buttons between the text and Close."""
        return ()

    def show_lines(self, lines):
        text = "\n".join(lines)
        if self.text.GetValue() != text:
            self.text.ChangeValue(text)
            self.text.SetInsertionPoint(0)


class InfoDialog(ProfileTextDialog):
    """Lines of text with buttons under them: *commands*, (name, label,
    handler) triples."""

    def __init__(self, parent, title, lines, commands):
        self._commands = commands
        super().__init__(parent, title, lines)

    def _create_buttons(self):
        self.buttons = {}
        for name, label, handler in self._commands:
            self.buttons[name] = wx.Button(self, label=label)
            self.buttons[name].Bind(wx.EVT_BUTTON, handler)
        return self.buttons.values()

    def offer(self, **offered):
        """Show only the buttons that can be used now."""
        for name, button in self.buttons.items():
            if button.HasFocus() and not offered[name]:
                self.text.SetFocus()
            button.Show(offered[name])
        self.Layout()


def show_profile_text(parent, title, lines):
    previous = wx.Window.FindFocus()
    with ProfileTextDialog(parent, title, lines) as dialog:
        show_modal(dialog)
    restore_focus(previous)
