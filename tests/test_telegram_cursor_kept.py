"""The cursor of an open Telegram chat stays where the user left it when
messages around it, or the one it is on, are deleted or change their id."""

from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from telegram.list_rows import nearest_kept
from telegram.models import SENDING_FAILED, ChatKey, ChatPreview, MessagePreview
from telegram.panel_history import TelegramHistoryMixin
from telegram.presentation import Row
from telegram.service import TelegramEvent
from ui.telegram_panel import TelegramPanel

KEY = ChatKey("telegram", "test", 10)
UNREAD = ("unread", KEY)


def message(message_id, **fields):
    return MessagePreview(KEY, message_id, f"text {message_id}", 100 + abs(message_id), False, "messageText", True, **fields)


class NativeList:
    """A list control as Windows keeps it: deleting the focused row leaves the
    focus nowhere, deleting one above it moves it up."""

    def __init__(self):
        self.labels, self.focused, self.changes = [], -1, []

    def GetItemCount(self):
        return len(self.labels)

    def GetFocusedItem(self):
        return self.focused

    GetFirstSelected = GetFocusedItem

    def DeleteItem(self, index):
        self.changes.append(("delete", self.labels.pop(index)))
        if index == self.focused:
            self.focused = -1
        elif index < self.focused:
            self.focused -= 1

    def InsertItem(self, index, label):
        self.labels.insert(index, label)
        self.changes.append(("insert", label))
        if 0 <= self.focused and index <= self.focused:
            self.focused += 1

    def SetItemText(self, index, label):
        self.labels[index] = label

    def Focus(self, index):
        self.focused = index

    Select = Focus

    def Freeze(self):
        pass

    Thaw = Freeze

    def EnsureVisible(self, index):
        assert 0 <= index < len(self.labels)


class Panel(TelegramHistoryMixin):
    _set_message_rows = TelegramPanel._set_message_rows

    def __init__(self, ids, *, focus=None, unread=None):
        self.account_id = "test"
        self._current_chat = ChatPreview(KEY, "Ala", "", 0, 0, True, "chatTypePrivate")
        self._service = Mock()
        self._connection_generation = 1
        self._history_refresh_call = None
        self._history_generation = 0
        self._reset_history()
        self._message_list_mode = "classic"
        self._pasted_picture_sent = Mock()
        self.main_window = SimpleNamespace(settings={}, combined_chats_panel=None)
        self.messages_list = NativeList()
        self._unread = unread
        self._unread_row = None
        self._message_rows = []
        self._messages = [message(item) for item in ids]
        self._refresh_messages()
        for name in ("_invalidate_message_properties", "_observe_call_history_change", "_schedule_history_refresh",
                     "_confirm_sent", "_set_status", "_delete_sent_voice", "_message_notices"):
            setattr(self, name, Mock())
        self._observe_bulk_send = self._observe_remote_send = self._observe_voice_send = Mock(return_value=False)
        if focus is not None:
            self.messages_list.Focus(self.keys().index(focus))

    def IsBeingDeleted(self):
        return False

    def IsShownOnScreen(self):
        return False

    def _refresh_messages(self):
        rows = []
        self._unread_row = None
        for item in self._messages:
            if self._unread is not None and self._unread_row is None and item.message_id >= self._unread:
                self._unread_row = len(rows)
                rows.append(Row(UNREAD, "unread"))
            rows.append(Row((KEY, item.message_id), f"{item.send_state}{item.text}", item))
        self._set_message_rows(rows)

    def keys(self):
        return [row.key if row.message is None else row.message.message_id for row in self._message_rows]

    def focused(self):
        return self.keys()[self.messages_list.focused]

    def delete(self, *ids):
        TelegramPanel._on_event_ui(self, 1, TelegramEvent("message_changed", {
            "chat_id": KEY.chat_id, "message_ids": list(ids)}))


@pytest.mark.parametrize("focus, deleted, then", [
    (3, [1], 3), (3, [5], 3), (3, [1, 2, 4, 5], 3),  # Others went: the same message.
    (3, [3], 2), (3, [2, 3], 1), (3, [2, 3, 4], 1),  # This one went: the nearest above.
    (1, [1], 2), (3, [1, 2, 3], 4),  # Nothing above: the nearest below.
    (5, [5], 4), (5, [1, 5], 4),
])
def test_a_deletion_leaves_the_cursor_on_its_message_or_on_the_neighbour(focus, deleted, then):
    panel = Panel([1, 2, 3, 4, 5], focus=focus)
    panel.delete(*deleted)
    assert panel.focused() == then
    assert panel.messages_list.labels == [row.label for row in panel._message_rows]


def test_a_deletion_does_not_bring_the_cursor_back_to_the_unread_row():
    panel = Panel(range(1, 11), focus=8, unread=3)
    panel.delete(8)
    assert panel.focused() == 7
    panel.delete(3)  # The first unread one: the row goes on to the next.
    assert panel.focused() == 7 and panel.keys()[2:4] == [UNREAD, 4]


def test_the_unread_row_itself_gone_leaves_the_cursor_above_it():
    panel = Panel([1, 2, 3, 4], focus=UNREAD, unread=3)
    panel.delete(3, 4)
    assert panel.keys() == [1, 2] and panel.focused() == 2


def test_every_message_deleted_empties_the_list():
    panel = Panel([1, 2], focus=2)
    panel.delete(1, 2)
    assert panel.keys() == [] and panel.messages_list.focused == -1


def test_a_chat_that_opens_still_starts_at_the_unread_row_or_at_the_end():
    assert Panel([1, 2, 3], unread=2).focused() == UNREAD
    assert Panel([1, 2, 3]).focused() == 3
    panel = Panel([1, 2, 3], focus=1)
    panel._messages = [message(item) for item in (10, 11)]  # Another window of the history.
    panel._refresh_messages()
    assert panel.focused() == 11


def test_nearest_kept_without_a_cursor_leaves_the_choice_to_the_list():
    rows = [Row("a", "a"), Row("b", "b")]
    assert nearest_kept(rows, rows[:1], -1) == -1
    assert nearest_kept([], rows, 0) == -1
    assert nearest_kept(rows, [], 1) == -1


@pytest.mark.parametrize("kind, state", [("sent", ""), ("send_failed", SENDING_FAILED)])
def test_the_cursor_stays_on_your_message_when_telegram_gives_it_its_lasting_id(kind, state):
    panel = Panel([1, 2], focus=2, unread=2)
    panel._messages.append(message(-5, send_state="messageSendingStatePending"))
    panel._messages[-1] = replace(panel._messages[-1], date=200)
    panel._refresh_messages()
    panel.messages_list.Focus(panel.keys().index(-5))
    panel.messages_list.changes.clear()
    TelegramPanel._on_event_ui(panel, 1, TelegramEvent(kind, {
        "chat_id": KEY.chat_id, "old_message_id": -5, "new_message_id": 3, "content_type": "messageText"}))
    assert panel.focused() == 3 and panel._messages[-1].send_state == state
    assert panel.messages_list.changes == []  # Nothing for a screen reader to lose its place over.
    assert panel._message_rows[-1].key == (KEY, 3)


def test_a_sent_message_already_shown_under_its_lasting_id_is_not_doubled():
    panel = Panel([1, 2, 3], focus=2)
    panel._messages.append(replace(message(-5), date=200))
    panel._refresh_messages()
    panel.messages_list.Focus(panel.keys().index(-5))
    panel._replace_sent_message(-5, 3, "")
    assert panel.keys() == [1, 2, 3] and panel.focused() == 3
    panel._replace_sent_message(-6, 4, "")  # One that is not shown.
    assert panel.keys() == [1, 2, 3]
