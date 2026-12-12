"""Searching inside the open Telegram chat (Ctrl+Shift+F), with the bar and
keys of a WhatsApp chat (ui/conversation_panel/message_search.py). Telegram
itself searches the chat's, or the open topic's, whole history; the first
result is the newest message, the next ones are older."""

from __future__ import annotations

from dataclasses import dataclass, field

import wx

from ui.accessible import AccessibleSearchNextResult, AccessibleSearchPrevResult
from ui.conversation_panel.chat_list_selection import is_inside
from ui.shortcut_bindings import command_key_event

from .list_rows import focus_row
from .models import ChatKey, message_from_td
from .panel_message_actions import message_identity

_SEARCHING_AFTER_MS = 1000  # A search that takes longer says so.


@dataclass(eq=False)
class Find:
    key: ChatKey
    query: str
    found: list = field(default_factory=list)  # Messages, the newest first.
    total: int = 0
    older: int = 0  # Where the search for older ones goes on; 0 when there are none.
    loaded: bool = False
    index: int = -1
    asked: object = None  # The service whose answer is awaited.
    cursor: tuple | None = None  # The message the cursor was on when the key was pressed.


class TelegramFindMixin:
    _find = None
    _find_panel = None

    def _init_find(self, parent, sizer):
        panel = self._find_panel = wx.Panel(parent)
        row = wx.BoxSizer(wx.HORIZONTAL)

        def button(handler, accessible=None):
            control = wx.Button(panel)
            control.Bind(wx.EVT_BUTTON, lambda event: handler())
            if accessible is not None:
                control.SetAccessible(accessible)
            return control

        self._find_close_button = button(self._close_find)
        self._find_label = wx.StaticText(panel)
        self._find_field = wx.TextCtrl(panel, style=wx.TE_DONTWRAP | wx.TE_PROCESS_ENTER)
        self._find_field.Bind(wx.EVT_KEY_DOWN, self._on_find_key)
        self._find_previous_button = button(self._find_previous, AccessibleSearchPrevResult())
        self._find_next_button = button(self._find_next, AccessibleSearchNextResult())
        for control in (self._find_close_button, self._find_label, self._find_field,
                        self._find_previous_button, self._find_next_button):
            row.Add(control, 1 if control is self._find_field else 0, wx.ALIGN_CENTER_VERTICAL | wx.RIGHT, 5)
        panel.SetSizer(row)
        panel.Hide()
        sizer.Add(panel, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 5)
        self._refresh_find_labels()

    def _refresh_find_labels(self):
        for control, key in ((self._find_close_button, "search_close"), (self._find_label, "search_in_conv"),
                             (self._find_previous_button, "search_prev_result"),
                             (self._find_next_button, "search_next_result")):
            control.SetLabel(self.i18n.t(key))

    def _find_open(self):
        return self._find_panel is not None and self._find_panel.IsShown()

    def _open_find(self):
        if self._current_chat is None:
            return
        self._find_panel.Show()
        self.messages_pane.Layout()
        self._find_field.SetFocus()

    def _hide_find(self):
        self._find = None
        if self._find_open():
            self._find_panel.Hide()
            self._find_field.ChangeValue("")
            self.messages_pane.Layout()

    def _close_find(self):
        if self._find_open():
            self.messages_list.SetFocus()
            self._hide_find()

    def _escape_closes_find(self):
        return self._find_open() and bool(
            self.main_window.settings.get("user_interface", {}).get("escape_clears_message_search", True))

    def _escape_find(self):
        """The bar goes away; the focus stays where it is unless that is in the bar."""
        if is_inside(wx.Window.FindFocus(), self._find_panel):
            self._close_find()
        else:
            self._hide_find()
        self.main_window.output(self.i18n.t("message_search_cleared"), interrupt=True)

    def _on_find_key(self, event):
        event = command_key_event(self, "search", event)
        if event.GetKeyCode() not in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            event.Skip()
        elif event.ShiftDown():
            self._find_previous()
        else:
            self._find_next()

    def _find_next(self):
        self._find_step(1)

    def _find_previous(self):
        self._find_step(-1)

    def _nothing_found(self):
        self.main_window.output(self.i18n.t("search_no_results"), interrupt=True)

    def _find_step(self, step):
        chat = self._current_chat
        query = self._find_field.GetValue().strip() if self._find_open() else ""
        if self._service is None or chat is None or not query:
            self._nothing_found()
            return
        find = self._find
        if find is None or (find.key, find.query) != (chat.key, query):
            find = self._find = Find(chat.key, query)
        if find.asked is self._service:  # The key is held down, or pressed again: the answer will do for all.
            find.cursor = message_identity(self._selected_message())
            return
        index = find.index + step if find.index >= 0 else 0
        if not find.loaded or (index >= len(find.found) and find.older):
            self._load_found(find, step)
        elif not find.found:
            self._nothing_found()
        elif index < 0 and find.older:
            self._show_found(find, 0)  # The oldest result is not known yet.
        else:
            self._show_found(find, index % len(find.found))

    def _ask_for_found(self, find, request, received, failed):
        """Wait for one answer at a time. *received* and *failed* must check
        with _find_expected() that they come in time."""
        find.asked, find.cursor = self._service, message_identity(self._selected_message())

        def answered(handler):
            def handle(*response):
                find.asked = None
                handler(*response)
            return handle

        self._after_operation(request, answered(received), fallback=answered(failed),
                              valid=lambda: self._find is find)
        wx.CallLater(_SEARCHING_AFTER_MS, self._say_searching, find, request)

    def _say_searching(self, find, request):
        if self and self._find is find and not request.done():
            self.main_window.output(self.i18n.t("telegram_searching"))

    def _find_expected(self, find):
        """The same search, its text unchanged, and the cursor in the messages where it was."""
        chat = self._current_chat
        return (self._find is find and chat is not None and chat.key == find.key
                and self._find_field.GetValue().strip() == find.query
                and message_identity(self._selected_message()) == find.cursor)

    def _load_found(self, find, step):
        request = self._service.chat_action(find.key, "searchChatMessages", query=find.query,
                                            from_message_id=find.older, offset=0, limit=100)

        def received(response):
            known = {message.message_id for message in find.found}
            page = [message_from_td(raw, self.account_id, fallback_topic=find.key.topic_id)
                    for raw in response.get("messages") or () if raw and raw.get("id")]
            page = [message for message in page if message.key == find.key and message.message_id not in known]
            find.found.extend(page)
            find.loaded = True
            find.older = (response.get("next_from_message_id") or 0) if page else 0
            find.total = max(find.total, response.get("total_count") or 0, len(find.found)) if find.older else len(
                find.found)
            if self._find_expected(find):
                self._find_step(step)

        def failed():
            if self._find_expected(find):
                self._set_status("telegram_action_failed")

        self._ask_for_found(find, request, received, failed)

    def _show_found(self, find, index):
        while find.found[index].message_id in self._removed_message_ids:  # Deleted since it was found.
            del find.found[index]
            find.total -= 1
            if not find.found:
                self._nothing_found()
                return
            index %= len(find.found)
        message = find.found[index]
        if self._select_found(find, index):
            return
        generation = self._history_generation

        def show(response):
            if not (self._find_expected(find) and self._history_is_current(find.key, generation)):
                return
            if message.message_id in self._removed_message_ids:
                self._show_found(find, index)
                return
            self._show_history_around(message, response)
            self._select_found(find, index)

        request = self._service.history(find.key, before_message_id=message.message_id, offset=-15, limit=40)
        self._ask_for_found(find, request, show, lambda: show({}))

    def _select_found(self, find, index):
        """Move the cursor in the messages to the result, when it is there.
        The focus stays where it is, as in WhatsApp."""
        row = self._message_row_for(find.found[index].message_id)
        if row is None:
            return False
        find.index = index
        focus_row(self.messages_list, row)
        self.messages_list.EnsureVisible(row)
        self._view_focused_message(row)
        self._update_message_actions()
        self.main_window.output(self.i18n.t("search_result").format(current=index + 1, total=find.total),
                                interrupt=True)
        return True
